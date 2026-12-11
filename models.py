"""
Tabelas do banco de dados (usuários, chats, mensagens e configurações) e funções de apoio.
"""
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy

from config import Config, modelo_gemini

db = SQLAlchemy()


def agora() -> datetime:
    """Data e hora atuais em UTC (sem fuso, igual em SQLite e PostgreSQL)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt: datetime | None) -> str | None:
    """Converte a data para texto ISO com 'Z' (UTC), que o JavaScript entende."""
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


# ---------------------------------------------------------------- Usuários
class User(db.Model):
    __tablename__ = "usuarios"
    id = db.Column(db.Integer, primary_key=True)
    login = db.Column(db.String(32), unique=True, nullable=False, index=True)
    senha_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    ativo = db.Column(db.Boolean, nullable=False, default=True)
    versao_token = db.Column(db.Integer, nullable=False, default=1)  # muda ao trocar a senha: derruba sessões antigas
    falhas_login = db.Column(db.Integer, nullable=False, default=0)
    bloqueado_ate = db.Column(db.DateTime)                           # trava temporária após muitas senhas erradas
    criado_em = db.Column(db.DateTime, nullable=False, default=agora)
    ultimo_acesso = db.Column(db.DateTime)
    chats = db.relationship("Chat", backref="usuario", cascade="all, delete-orphan", passive_deletes=True)

    def para_dict(self) -> dict:
        return {"id": self.id, "login": self.login, "is_admin": self.is_admin, "ativo": self.ativo,
                "criado_em": iso(self.criado_em), "ultimo_acesso": iso(self.ultimo_acesso)}


# ---------------------------------------------------------------- Chats
class Chat(db.Model):
    __tablename__ = "chats"
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True)
    titulo = db.Column(db.String(80), nullable=False, default="Novo chat")
    criado_em = db.Column(db.DateTime, nullable=False, default=agora)
    atualizado_em = db.Column(db.DateTime, nullable=False, default=agora, index=True)
    mensagens = db.relationship("Message", backref="chat", cascade="all, delete-orphan", passive_deletes=True,
                                order_by="Message.id")

    def para_dict(self) -> dict:
        return {"id": self.id, "titulo": self.titulo, "criado_em": iso(self.criado_em), "atualizado_em": iso(self.atualizado_em)}


# ---------------------------------------------------------------- Mensagens
class Message(db.Model):
    __tablename__ = "mensagens"
    id = db.Column(db.Integer, primary_key=True)
    chat_id = db.Column(db.Integer, db.ForeignKey("chats.id", ondelete="CASCADE"), nullable=False, index=True)
    papel = db.Column(db.String(10), nullable=False)          # "user" ou "assistant"
    conteudo = db.Column(db.Text, nullable=False)
    provedor = db.Column(db.String(20))                       # groq / gemini (só para o admin acompanhar)
    bloqueada = db.Column(db.Boolean, nullable=False, default=False)  # tentativa de burlar regras: fica fora do contexto
    criado_em = db.Column(db.DateTime, nullable=False, default=agora, index=True)

    def para_dict(self) -> dict:
        return {"id": self.id, "papel": self.papel, "conteudo": self.conteudo, "criado_em": iso(self.criado_em)}


# ---------------------------------------------------------------- Configurações (alteradas pelo admin)
class Setting(db.Model):
    __tablename__ = "configuracoes"
    chave = db.Column(db.String(50), primary_key=True)
    valor = db.Column(db.Text, nullable=False, default="")


PADROES = {
    "provider": "env",       # env = usa AI_PROVIDER do .env; ou "groq" / "gemini"
    "groq_model": "",        # vazio = GROQ_MODEL do .env
    "gemini_model": "",      # vazio = GEMINI_MODEL do .env
    "temperature": "0.4",
    "allow_signup": "1",     # 1 = qualquer pessoa pode criar conta
    "info_extra": "",        # fatos recentes cadastrados pelo admin (ex.: resultados da Copa de 2026)
}


def ler_config(chave: str) -> str:
    item = db.session.get(Setting, chave)
    return item.valor if item else PADROES.get(chave, "")


def gravar_config(chave: str, valor: str) -> None:
    item = db.session.get(Setting, chave)
    if item:
        item.valor = valor
    else:
        db.session.add(Setting(chave=chave, valor=valor))


def config_efetiva() -> dict:
    """Junta o que veio do .env com o que o admin alterou no painel."""
    provider = ler_config("provider")
    try:
        temperatura = min(1.0, max(0.0, float(ler_config("temperature"))))
    except ValueError:
        temperatura = 0.4
    return {
        "provider": provider if provider in ("groq", "gemini") else Config.AI_PROVIDER,
        "groq_model": ler_config("groq_model") or Config.GROQ_MODEL,
        "gemini_model": modelo_gemini(ler_config("gemini_model") or Config.GEMINI_MODEL),
        "temperature": temperatura,
        "allow_signup": ler_config("allow_signup") == "1",
        "info_extra": ler_config("info_extra").strip(),
    }
