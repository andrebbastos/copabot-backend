# Configuração do Gunicorn (servidor de produção usado no Render).
# Uso: gunicorn -c gunicorn.conf.py app:app
import os

bind = f"0.0.0.0:{os.getenv('PORT', '10000')}"        # o Render informa a porta em PORT
workers = int(os.getenv("WEB_CONCURRENCY", "2"))      # processos (2 cabem no plano gratuito)
worker_class = "gthread"                              # cada processo atende vários usuários com threads
threads = int(os.getenv("GUNICORN_THREADS", "4"))
timeout = 120                                         # a IA pode levar alguns segundos para responder
graceful_timeout = 30
keepalive = 5
preload_app = True                                    # cria tabelas e o admin uma única vez antes de abrir os processos
accesslog = "-"                                       # logs aparecem no painel do Render
errorlog = "-"
loglevel = os.getenv("LOG_LEVEL", "info").lower()
