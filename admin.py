"""
Painel do administrador: gestão de usuários, configurações da IA e situação das chaves.
"""
import time

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func
from werkzeug.security import generate_password_hash

import ia
from auth import admin_required, erro, problemas_senha, texto_problemas
from config import Config
from models import Chat, Message, User, config_efetiva, db, gravar_config, ler_config

bp = Blueprint("admin", __name__, url_prefix="/api/admin")


def _usuario_alvo(usuario_id: int):
    usuario = db.session.get(User, usuario_id)
    if not usuario:
        return None, erro("Usuário não encontrado.", 404)
    if usuario.id == g.user.id:
        return None, erro("Você não pode alterar a sua própria conta por aqui.", 400)
    return usuario, None


# ----------------------------------------------------------------------------- usuários
@bp.get("/usuarios")
@admin_required
def listar_usuarios():
    chats = dict(db.session.query(Chat.usuario_id, func.count(Chat.id)).group_by(Chat.usuario_id).all())
    usuarios = User.query.order_by(User.is_admin.desc(), User.login).all()
    return jsonify(usuarios=[{**u.para_dict(), "chats": chats.get(u.id, 0), "voce": u.id == g.user.id} for u in usuarios])


@bp.patch("/usuarios/<int:usuario_id>")
@admin_required
def alterar_usuario(usuario_id):
    """Bloqueia/desbloqueia ou dá/tira permissão de administrador."""
    usuario, falha = _usuario_alvo(usuario_id)
    if falha:
        return falha
    dados = request.get_json(silent=True) or {}
    if "ativo" in dados:
        usuario.ativo = bool(dados["ativo"])
        usuario.versao_token += 1       # derruba a sessão aberta do usuário
    if "is_admin" in dados:
        usuario.is_admin = bool(dados["is_admin"])
    db.session.commit()
    return jsonify(usuario=usuario.para_dict())


@bp.post("/usuarios/<int:usuario_id>/senha")
@admin_required
def redefinir_senha(usuario_id):
    usuario, falha = _usuario_alvo(usuario_id)
    if falha:
        return falha
    senha = str((request.get_json(silent=True) or {}).get("senha", ""))
    faltas = problemas_senha(senha)
    if faltas:
        return erro(texto_problemas(faltas), 400)
    usuario.senha_hash = generate_password_hash(senha)
    usuario.versao_token += 1
    usuario.falhas_login, usuario.bloqueado_ate = 0, None
    db.session.commit()
    return jsonify(ok=True)


@bp.delete("/usuarios/<int:usuario_id>")
@admin_required
def excluir_usuario(usuario_id):
    usuario, falha = _usuario_alvo(usuario_id)
    if falha:
        return falha
    db.session.delete(usuario)     # os chats e mensagens dele vão junto
    db.session.commit()
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- configurações
@bp.get("/config")
@admin_required
def ler_configuracoes():
    return jsonify(
        valores={chave: ler_config(chave) for chave in ("provider", "groq_model", "gemini_model", "temperature", "allow_signup", "info_extra")},
        padroes={"provider": Config.AI_PROVIDER, "groq_model": Config.GROQ_MODEL, "gemini_model": Config.GEMINI_MODEL},
        chaves={"groq": len(Config.GROQ_API_KEYS), "gemini": len(Config.GEMINI_API_KEYS)},
    )


@bp.put("/config")
@admin_required
def salvar_configuracoes():
    dados = request.get_json(silent=True) or {}
    if "provider" in dados:
        if dados["provider"] not in ("env", "groq", "gemini"):
            return erro("Provedor inválido.", 400)
        gravar_config("provider", dados["provider"])
    for chave in ("groq_model", "gemini_model"):
        if chave in dados:
            gravar_config(chave, str(dados[chave]).strip()[:100])
    if "temperature" in dados:
        try:
            gravar_config("temperature", str(min(1.0, max(0.0, float(dados["temperature"])))))
        except (TypeError, ValueError):
            return erro("Temperatura inválida.", 400)
    if "allow_signup" in dados:
        gravar_config("allow_signup", "1" if dados["allow_signup"] else "0")
    if "info_extra" in dados:
        gravar_config("info_extra", str(dados["info_extra"]).strip()[:3000])
    db.session.commit()
    return jsonify(ok=True, efetiva=config_efetiva())


# ----------------------------------------------------------------------------- situação da IA
@bp.get("/status")
@admin_required
def status():
    cfg = config_efetiva()
    return jsonify(
        provedor_principal=cfg["provider"],
        modelos={"groq": cfg["groq_model"], "gemini": cfg["gemini_model"]},
        slots=ia.status_slots(),
        totais={
            "usuarios": User.query.count(),
            "chats": Chat.query.count(),
            "mensagens": Message.query.filter_by(papel="user").count(),
            "bloqueadas": Message.query.filter_by(papel="user", bloqueada=True).count(),
        },
    )


@bp.post("/testar")
@admin_required
def testar_ia():
    """Faz uma pergunta mínima para conferir se as chaves estão funcionando."""
    cfg = config_efetiva()
    inicio = time.time()
    try:
        texto, provedor, modelo = ia.responder(
            [{"role": "system", "content": "Responda apenas com a palavra OK."}, {"role": "user", "content": "Teste de conexão."}], cfg)
    except ia.IAIndisponivel as falha:
        return jsonify(ok=False, erro=str(falha), slots=ia.status_slots())
    return jsonify(ok=True, provedor=provedor, modelo=modelo, ms=int((time.time() - inicio) * 1000),
                   resposta=texto[:80], slots=ia.status_slots())
