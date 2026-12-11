"""
Configurações do backend do CopaBot.

Localmente os valores vêm do arquivo .env; no Render, das variáveis de ambiente do serviço.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")  # não sobrescreve variáveis que já existem no sistema

# Modelo padrão do Gemini (substituto oficial do gemini-2.5-flash, desligado pelo Google em 01/12/2026)
GEMINI_PADRAO = "gemini-3.5-flash-lite"
# Famílias que o Google trata como legadas/desligadas na API do Gemini (guia oficial
# google-gemini/gemini-skills). Se o .env, o Render ou o painel do admin ainda pedirem
# uma delas, o CopaBot usa o padrão acima em vez de falhar com "modelo não encontrado".
GEMINI_DESLIGADOS = ("gemini-1.", "gemini-2.0-", "gemini-2.5-")


def modelo_gemini(nome: str | None) -> str:
    """Devolve o modelo do Gemini a usar, trocando os legados pelo padrão."""
    nome = (nome or "").strip().removeprefix("models/")
    return GEMINI_PADRAO if not nome or nome.lower().startswith(GEMINI_DESLIGADOS) else nome

# Valores de exemplo que não devem ser tratados como chave de verdade
_EXEMPLOS = ("cole", "sua_chave", "your_", "xxx", "<")


def _chaves(nome: str) -> list[str]:
    """Lê uma ou várias chaves (separadas por vírgula), ignorando valores de exemplo."""
    brutas = os.getenv(nome, "")
    return [c.strip() for c in brutas.split(",") if c.strip() and not c.strip().lower().startswith(_EXEMPLOS)]


def _int(nome: str, padrao: int) -> int:
    try:
        return int(os.getenv(nome, padrao))
    except ValueError:
        return padrao


def _url_banco() -> str:
    """SQLite local por padrão; PostgreSQL quando DATABASE_URL existir (ex.: Render)."""
    url = os.getenv("DATABASE_URL", "").strip()
    if not url and os.getenv("RENDER"):   # o Render define RENDER; lá o disco é apagado a cada reinício
        raise RuntimeError("DATABASE_URL vazio: no Render informe a Internal Database URL do PostgreSQL "
                           "(sem banco, usuários e chats seriam apagados a cada reinício).")
    if not url:
        pasta = BASE_DIR / "instance"
        pasta.mkdir(exist_ok=True)
        return "sqlite:///" + (pasta / "copabot.db").as_posix()
    # O Render entrega "postgres://..." ou "postgresql://...": o SQLAlchemy precisa saber que o driver é o psycopg 3
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class Config:
    # ---------- IA generativa ----------
    AI_PROVIDER = os.getenv("AI_PROVIDER", "groq").strip().lower()
    if AI_PROVIDER not in ("groq", "gemini"):
        AI_PROVIDER = "groq"
    GROQ_API_KEYS = _chaves("GROQ_API_KEY")
    GEMINI_API_KEYS = _chaves("GEMINI_API_KEY")
    GROQ_MODEL = os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"
    GEMINI_MODEL = modelo_gemini(os.getenv("GEMINI_MODEL"))
    GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "").strip() or "https://api.groq.com/openai/v1"
    GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL", "").strip() or "https://generativelanguage.googleapis.com/v1beta/openai/"
    AI_TIMEOUT = _int("AI_TIMEOUT", 60)                  # segundos de espera por resposta da IA
    GROQ_MAX_TOKENS = _int("GROQ_MAX_TOKENS", 2048)      # tamanho máximo da resposta no Groq
    GEMINI_MAX_TOKENS = _int("GEMINI_MAX_TOKENS", 4096)  # no Gemini o "pensamento" também conta

    # ---------- Segurança e sessão ----------
    SECRET_KEY = os.getenv("SECRET_KEY", "").strip()     # vazio = gerada e guardada no banco
    TOKEN_DIAS = _int("TOKEN_DIAS", 7)                   # validade do login
    # Sites (frontend) autorizados a chamar a API. Qualquer outra origem recebe 403.
    CORS_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    ADMIN_LOGIN = "ronaldofenomeno"
    ADMIN_SENHA_INICIAL = "ronaldofenomeno"

    # ---------- Conversa ----------
    MAX_CARACTERES = _int("MAX_CARACTERES", 2000)            # tamanho máximo de uma pergunta
    HISTORICO_MENSAGENS = _int("HISTORICO_MENSAGENS", 20)    # mensagens anteriores enviadas como contexto
    HISTORICO_CARACTERES = _int("HISTORICO_CARACTERES", 12000)
    LIMITE_POR_MINUTO = _int("LIMITE_POR_MINUTO", 15)        # perguntas por usuário por minuto

    # ---------- Banco ----------
    DATABASE_URL = _url_banco()
    # No PostgreSQL as tabelas ficam num esquema próprio: dá para dividir o banco gratuito do Render com outro projeto
    DB_SCHEMA = "copabot"
