"""
CopaBot — API do chatbot especialista em Copa do Mundo de futebol.

Este repositório é só o backend (a API). O site fica no repositório do frontend e
conversa com esta API pelo endereço configurado na constante API_URL do app.js.

Rodar no computador:   uv run python app.py                    (abre em http://127.0.0.1:5000)
Rodar em produção:     gunicorn -c gunicorn.conf.py app:app    (usado pelo Render)
"""
import logging
import os
import secrets

from flask import Flask, jsonify, request
from flask_cors import CORS
from sqlalchemy import event, text
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash

import admin
import auth
import chat
import ia
from config import Config
from models import Setting, User, db

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("copabot")


def _segredo() -> str:
    """SECRET_KEY do .env; se não houver, gera uma e guarda no banco (fica igual entre reinícios)."""
    if Config.SECRET_KEY:
        return Config.SECRET_KEY
    item = db.session.get(Setting, "secret_key")
    if not item:
        item = Setting(chave="secret_key", valor=secrets.token_urlsafe(48))
        db.session.add(item)
        db.session.commit()
    return item.valor


def _criar_admin() -> None:
    """Garante que a conta de administrador padrão exista."""
    if not User.query.filter_by(login=Config.ADMIN_LOGIN).first():
        db.session.add(User(login=Config.ADMIN_LOGIN, senha_hash=generate_password_hash(Config.ADMIN_SENHA_INICIAL), is_admin=True))
        db.session.commit()
        log.info("Conta de administrador '%s' criada.", Config.ADMIN_LOGIN)


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)   # sem arquivos estáticos: a API não entrega o site
    app.json.ensure_ascii = False                # acentos legíveis no JSON
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 # pedidos maiores que 64 KB são recusados (413)

    # ---------- Banco de dados ----------
    sqlite = Config.DATABASE_URL.startswith("sqlite")
    app.config["SQLALCHEMY_DATABASE_URI"] = Config.DATABASE_URL
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": True,
        "connect_args": {"timeout": 15} if sqlite else {"options": f"-csearch_path={Config.DB_SCHEMA}"},
    }
    db.init_app(app)

    # ---------- CORS: só o site (frontend) autorizado pode chamar a API pelo navegador ----------
    CORS(app, resources={r"/api/*": {"origins": Config.CORS_ORIGINS}}, allow_headers=["Content-Type", "Authorization"], max_age=600)

    @app.before_request
    def bloquear_origem_desconhecida():
        """O CORS só esconde a resposta; aqui o pedido de um site não autorizado nem é executado."""
        origem = request.headers.get("Origin")
        if origem and "*" not in Config.CORS_ORIGINS and origem.rstrip("/") not in Config.CORS_ORIGINS:
            log.warning("Origem bloqueada: %s %s (Origin: %s)", request.method, request.path, origem)
            return jsonify(error="Este site não tem permissão para usar a API do CopaBot."), 403

    @app.after_request
    def cabecalhos_de_seguranca(resposta):
        resposta.headers["X-Content-Type-Options"] = "nosniff"
        resposta.headers["Referrer-Policy"] = "no-referrer"
        resposta.headers["Cache-Control"] = "no-store"   # respostas com dados de usuário não ficam em cache
        return resposta

    # ---------- Rotas ----------
    app.register_blueprint(auth.bp)
    app.register_blueprint(chat.bp)
    app.register_blueprint(admin.bp)

    with app.app_context():
        if sqlite:   # modo WAL: leituras não travam gravações (vários usuários ao mesmo tempo)
            @event.listens_for(db.engine, "connect")
            def _pragmas(conexao, _registro):
                cursor = conexao.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()
        else:        # PostgreSQL: cria o esquema próprio do projeto (as tabelas vão para dentro dele)
            with db.engine.begin() as conexao:
                conexao.execute(text(f"CREATE SCHEMA IF NOT EXISTS {Config.DB_SCHEMA}"))
        db.create_all()
        _criar_admin()
        app.config["SECRET_KEY"] = _segredo()
        db.engine.dispose()   # cada processo do gunicorn abre as próprias conexões

    if not ia.SLOTS:
        log.warning("Nenhuma chave de IA configurada: preencha GROQ_API_KEY e/ou GEMINI_API_KEY no .env")
    else:
        log.info("IA pronta: %d chave(s) Groq, %d chave(s) Gemini. Principal: %s",
                 len(Config.GROQ_API_KEYS), len(Config.GEMINI_API_KEYS), Config.AI_PROVIDER)
    if not Config.CORS_ORIGINS:
        log.warning("CORS_ORIGINS vazio: nenhum site consegue usar a API. Informe a URL do frontend.")

    @app.get("/")
    def inicio():
        return jsonify(servico="CopaBot API", status="ok")

    @app.get("/api/health")
    def saude():
        """Usado pelo Render e pelo frontend para saber se a API está no ar."""
        return jsonify(status="ok", servico="CopaBot")

    # ---------- Erros sempre em JSON ----------
    @app.errorhandler(HTTPException)
    def erro_http(e):
        if e.code == 413:
            return jsonify(error="Pedido grande demais."), 413
        return jsonify(error=e.description or e.name), e.code

    @app.errorhandler(Exception)
    def erro_geral(e):
        log.exception("Erro não tratado em %s %s", request.method, request.path)
        return jsonify(error="Erro interno no servidor. Tente novamente."), 500

    return app


app = create_app()

if __name__ == "__main__":
    porta = int(os.getenv("PORT", "5000"))
    print(f"\n  API do CopaBot rodando em http://127.0.0.1:{porta}\n")
    app.run(host="127.0.0.1", port=porta, debug=os.getenv("FLASK_DEBUG") == "1")
