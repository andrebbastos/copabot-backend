"""
Rotas dos chats: listar, renomear, excluir, ler mensagens e conversar com o CopaBot.
"""
from datetime import timedelta

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import func

import ia
import prompts
from auth import erro, login_required
from config import Config
from models import Chat, Message, agora, config_efetiva, db

bp = Blueprint("chat", __name__, url_prefix="/api")


def _chat_do_usuario(chat_id, usuario_id: int) -> Chat | None:
    """Busca um chat garantindo que ele pertence ao usuário logado."""
    try:
        return Chat.query.filter_by(id=int(chat_id), usuario_id=usuario_id).first()
    except (TypeError, ValueError):
        return None


def _titulo(texto: str) -> str:
    """Título automático: começo da primeira pergunta."""
    linha = " ".join(texto.split())
    return linha if len(linha) <= 60 else linha[:57].rstrip() + "..."


def _historico(chat_id: int) -> list[dict]:
    """Contexto da conversa: mensagens mais recentes dentro do limite de tamanho."""
    recentes = (Message.query.filter_by(chat_id=chat_id, bloqueada=False)
                .order_by(Message.id.desc()).limit(Config.HISTORICO_MENSAGENS).all())
    contexto, total = [], 0
    for m in recentes:
        total += len(m.conteudo)
        if total > Config.HISTORICO_CARACTERES and contexto:
            break
        contexto.append({"role": m.papel, "content": m.conteudo})
    contexto.reverse()
    while contexto and contexto[0]["role"] != "user":   # o contexto sempre começa por uma pergunta
        contexto.pop(0)
    return contexto


# ----------------------------------------------------------------------------- chats
@bp.get("/chats")
@login_required
def listar_chats():
    chats = Chat.query.filter_by(usuario_id=g.user.id).order_by(Chat.atualizado_em.desc()).all()
    return jsonify(chats=[c.para_dict() for c in chats])


@bp.patch("/chats/<int:chat_id>")
@login_required
def renomear_chat(chat_id):
    chat = _chat_do_usuario(chat_id, g.user.id)
    if not chat:
        return erro("Chat não encontrado.", 404)
    titulo = " ".join(str((request.get_json(silent=True) or {}).get("titulo", "")).split())[:80]
    if not titulo:
        return erro("Digite um nome para o chat.", 400)
    chat.titulo = titulo
    db.session.commit()
    return jsonify(chat=chat.para_dict())


@bp.delete("/chats/<int:chat_id>")
@login_required
def excluir_chat(chat_id):
    chat = _chat_do_usuario(chat_id, g.user.id)
    if not chat:
        return erro("Chat não encontrado.", 404)
    db.session.delete(chat)
    db.session.commit()
    return jsonify(ok=True)


@bp.get("/chats/<int:chat_id>/mensagens")
@login_required
def listar_mensagens(chat_id):
    chat = _chat_do_usuario(chat_id, g.user.id)
    if not chat:
        return erro("Chat não encontrado.", 404)
    return jsonify(chat=chat.para_dict(), mensagens=[m.para_dict() for m in chat.mensagens])


# ----------------------------------------------------------------------------- conversa
@bp.post("/mensagens")
@login_required
def enviar_mensagem():
    """Recebe a pergunta, consulta a IA com o contexto do chat e grava as duas mensagens.
    Sem chat_id, cria um chat novo (só depois que a resposta chega, para não deixar chats vazios)."""
    dados = request.get_json(silent=True) or {}
    texto = str(dados.get("conteudo", "")).strip()
    chat_id = dados.get("chat_id")
    usuario_id = g.user.id

    # 1) Validações
    if not texto:
        return erro("Escreva uma mensagem.", 400)
    if len(texto) > Config.MAX_CARACTERES:
        return erro(f"A mensagem pode ter no máximo {Config.MAX_CARACTERES} caracteres.", 400)
    if chat_id is not None and not _chat_do_usuario(chat_id, usuario_id):
        return erro("Chat não encontrado.", 404)

    # 2) Limite de perguntas por minuto (evita abuso e protege a cota das chaves)
    um_minuto = agora() - timedelta(minutes=1)
    recentes = (db.session.query(func.count(Message.id)).join(Chat)
                .filter(Chat.usuario_id == usuario_id, Message.papel == "user", Message.criado_em >= um_minuto).scalar())
    if recentes >= Config.LIMITE_POR_MINUTO:
        return erro("Você enviou muitas mensagens em pouco tempo. Aguarde um minuto.", 429, retry_after=60)

    # 3) Prepara o contexto e libera o banco enquanto a IA pensa
    cfg = config_efetiva()
    historico = _historico(int(chat_id)) if chat_id is not None else []
    codigo = prompts.canario(current_app.config["SECRET_KEY"])
    inicio = agora()
    db.session.close()

    # 4) Camadas de proteção + chamada à IA
    bloqueada, provedor = False, None
    if prompts.parece_manipulacao(texto):
        resposta, bloqueada = prompts.MSG_MANIPULACAO, True
    else:
        mensagens = [{"role": "system", "content": prompts.system_prompt(cfg, codigo)}, *historico,
                     {"role": "user", "content": texto}]
        try:
            resposta, provedor, _modelo = ia.responder(mensagens, cfg)
        except ia.IAIndisponivel as falha:
            return erro(str(falha), 503, retry_after=falha.retry_after)
        if prompts.vazou(resposta, codigo):
            resposta, bloqueada = prompts.MSG_MANIPULACAO, True

    # 5) Grava pergunta e resposta juntas
    if chat_id is None:
        chat = Chat(usuario_id=usuario_id, titulo=_titulo(texto))
        db.session.add(chat)
    else:
        chat = _chat_do_usuario(chat_id, usuario_id)
        if not chat:
            return erro("Este chat foi excluído enquanto a resposta era gerada.", 404)
    pergunta = Message(chat=chat, papel="user", conteudo=texto, bloqueada=bloqueada, criado_em=inicio)
    retorno = Message(chat=chat, papel="assistant", conteudo=resposta, provedor=provedor, bloqueada=bloqueada)
    chat.atualizado_em = agora()
    db.session.add_all([pergunta, retorno])
    db.session.commit()
    return jsonify(chat=chat.para_dict(), mensagens=[pergunta.para_dict(), retorno.para_dict()])
