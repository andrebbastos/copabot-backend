"""
Contas de usuário: cadastro, login, sessão (token) e regras de senha.

O login devolve um token assinado com a SECRET_KEY. O frontend envia esse token no cabeçalho
"Authorization: Bearer <token>" em cada pedido (funciona entre domínios: Static Site do Render ou
GitHub Pages chamando a API do Web Service).
"""
import re
from datetime import timedelta
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from models import User, agora, config_efetiva, db

bp = Blueprint("auth", __name__, url_prefix="/api/auth")

LOGIN_RE = re.compile(r"^[a-z0-9._-]{3,32}$")
MAX_FALHAS = 5            # senhas erradas seguidas antes de travar o login
TRAVA_MINUTOS = 2


# ----------------------------------------------------------------------------- apoio
def erro(mensagem: str, status: int, **extra):
    """Resposta de erro padrão da API."""
    return jsonify(error=mensagem, **extra), status


def problemas_senha(senha: str) -> list[str]:
    """Regras de senha para usuários comuns. Lista vazia = senha aceita."""
    faltas = []
    if len(senha) < 8:
        faltas.append("ter no mínimo 8 caracteres")
    if not any(c.isupper() for c in senha):
        faltas.append("ter pelo menos uma letra maiúscula")
    if not any(c.isdigit() for c in senha):
        faltas.append("ter pelo menos um número")
    if not any(not c.isalnum() and not c.isspace() for c in senha):
        faltas.append("ter pelo menos um caractere especial (ex.: ! @ # $ %)")
    if len(senha) > 128:
        faltas.append("ter no máximo 128 caracteres")
    return faltas


def texto_problemas(faltas: list[str]) -> str:
    return "A senha precisa " + ", ".join(faltas) + "."


def _assinador() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="copabot-sessao")


def gerar_token(usuario: User) -> str:
    return _assinador().dumps({"uid": usuario.id, "v": usuario.versao_token})


def resposta_sessao(usuario: User):
    return jsonify(token=gerar_token(usuario), usuario=usuario.para_dict())


# ----------------------------------------------------------------------------- proteção das rotas
def login_required(funcao):
    """Exige um token válido e coloca o usuário em g.user."""
    @wraps(funcao)
    def interna(*args, **kwargs):
        cabecalho = request.headers.get("Authorization", "")
        if not cabecalho.startswith("Bearer "):
            return erro("Faça login para continuar.", 401)
        try:
            dados = _assinador().loads(cabecalho[7:], max_age=Config.TOKEN_DIAS * 86400)
        except SignatureExpired:
            return erro("Sua sessão expirou. Entre novamente.", 401)
        except BadSignature:
            return erro("Sessão inválida. Entre novamente.", 401)
        usuario = db.session.get(User, dados.get("uid"))
        if not usuario or usuario.versao_token != dados.get("v"):
            return erro("Sua sessão foi encerrada. Entre novamente.", 401)
        if not usuario.ativo:
            return erro("Sua conta foi bloqueada pelo administrador.", 401)
        g.user = usuario
        return funcao(*args, **kwargs)
    return interna


def admin_required(funcao):
    """Exige login de administrador."""
    @wraps(funcao)
    @login_required
    def interna(*args, **kwargs):
        if not g.user.is_admin:
            return erro("Apenas administradores podem fazer isso.", 403)
        return funcao(*args, **kwargs)
    return interna


# ----------------------------------------------------------------------------- rotas
@bp.get("/config")
def config_publica():
    """Informações que a tela de login precisa (ex.: se o cadastro está aberto)."""
    return jsonify(allow_signup=config_efetiva()["allow_signup"])


@bp.post("/register")
def cadastrar():
    dados = request.get_json(silent=True) or {}
    login = str(dados.get("login", "")).strip().lower()
    senha = str(dados.get("senha", ""))
    if not config_efetiva()["allow_signup"]:
        return erro("O cadastro de novas contas está fechado. Fale com o administrador.", 403)
    if not LOGIN_RE.match(login):
        return erro("O login deve ter de 3 a 32 caracteres: letras sem acento, números, ponto, hífen ou sublinhado.", 400)
    faltas = problemas_senha(senha)
    if faltas:
        return erro(texto_problemas(faltas), 400)
    if User.query.filter_by(login=login).first():
        return erro("Esse login já está em uso. Escolha outro.", 409)
    usuario = User(login=login, senha_hash=generate_password_hash(senha), ultimo_acesso=agora())
    db.session.add(usuario)
    db.session.commit()
    return resposta_sessao(usuario), 201


@bp.post("/login")
def entrar():
    dados = request.get_json(silent=True) or {}
    login = str(dados.get("login", "")).strip().lower()
    senha = str(dados.get("senha", ""))
    usuario = User.query.filter_by(login=login).first()
    if usuario and usuario.bloqueado_ate and usuario.bloqueado_ate > agora():
        segundos = int((usuario.bloqueado_ate - agora()).total_seconds()) + 1
        return erro(f"Muitas tentativas. Tente de novo em {segundos} segundos.", 429, retry_after=segundos)
    if not usuario or not check_password_hash(usuario.senha_hash, senha):
        if usuario:   # conta tentativas erradas para travar ataques de força bruta
            usuario.falhas_login += 1
            if usuario.falhas_login >= MAX_FALHAS:
                usuario.bloqueado_ate = agora() + timedelta(minutes=TRAVA_MINUTOS)
                usuario.falhas_login = 0
            db.session.commit()
        return erro("Login ou senha incorretos.", 401)
    if not usuario.ativo:
        return erro("Sua conta foi bloqueada pelo administrador.", 403)
    usuario.falhas_login = 0
    usuario.bloqueado_ate = None
    usuario.ultimo_acesso = agora()
    db.session.commit()
    return resposta_sessao(usuario)


@bp.get("/me")
@login_required
def eu():
    g.user.ultimo_acesso = agora()
    db.session.commit()
    return jsonify(usuario=g.user.para_dict())


@bp.post("/senha")
@login_required
def trocar_senha():
    """O próprio usuário troca a senha (a nova segue as regras de segurança)."""
    dados = request.get_json(silent=True) or {}
    atual, nova = str(dados.get("atual", "")), str(dados.get("nova", ""))
    if not check_password_hash(g.user.senha_hash, atual):
        return erro("A senha atual está incorreta.", 400)
    faltas = problemas_senha(nova)
    if faltas:
        return erro(texto_problemas(faltas), 400)
    g.user.senha_hash = generate_password_hash(nova)
    g.user.versao_token += 1          # encerra as sessões abertas em outros aparelhos
    db.session.commit()
    return resposta_sessao(g.user)
