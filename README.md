# CopaBot: API (backend)

> **Toda Copa tem uma história. O CopaBot conhece todas.**

Backend do **CopaBot**, o chatbot especialista em **Copa do Mundo de futebol**. Ele responde só sobre Copas do Mundo e recusa qualquer outro assunto, inclusive futebol de clubes.

| Repositório | O que tem | Onde publica |
|---|---|---|
| **copabot-backend** (este) | API em Python + Flask + Gunicorn, banco, IA | Render **Web Service** |
| copabot-frontend | Site em HTML + CSS + JavaScript puro | Render **Static Site** (ou GitHub Pages) |

```
Navegador ──> Static Site (só HTML/CSS/JS) ──fetch──> API_URL (Web Service) ──> Groq / Gemini
                                                          └──> PostgreSQL (usuários e chats)
```

## Como funciona

- **IA**: SDK da OpenAI apontado para o Groq ou para o Gemini. O provedor principal vem da variável `AI_PROVIDER`.
- **Troca invisível de chaves**: cada chave vira uma "vaga". Se uma chave atinge o limite (429), falha ou avisa que os tokens estão acabando, ela entra em pausa e a próxima assume, inclusive do outro provedor. O histórico vai inteiro a cada pergunta, então a conversa continua sem o usuário perceber.
- **Contexto**: as últimas mensagens do chat são enviadas junto com cada pergunta.
- **Usuários**: cadastro só com login e senha. A senha precisa de maiúscula, número, caractere especial e no mínimo 8 caracteres.
- **Admin já criado**: login `ronaldofenomeno`, senha `ronaldofenomeno`. Ele gerencia usuários (bloquear, redefinir senha, tornar admin, excluir), troca provedor, modelos e criatividade, abre ou fecha o cadastro e cadastra **informações atualizadas** (fatos novos que a IA ainda não conhece, como eventos depois da Copa de 2026).
- **Base de referência**: o system prompt (`prompts.py`) traz os dados confiáveis de todas as Copas até a de **2026** (campeão, final, artilheiros, prêmios, campanha do Brasil e recordes). Os modelos de IA foram treinados antes desse torneio, por isso eles só sabem de 2026 o que está nessa base. Para corrigir ou acrescentar um fato, edite a base ou use o campo de informações atualizadas no painel do admin.
- **Quiz interativo**: quando o usuário pede um quiz, a IA devolve as perguntas num bloco ```` ```quiz ```` (JSON). O backend valida o JSON, embaralha as opções e descarta qualquer gabarito escrito fora do bloco. O site mostra botões para responder e só exibe o placar e o gabarito no fim. Se o JSON vier quebrado, a API pede para a IA refazer uma vez.

## Rodar no computador (Windows, PowerShell)

1. Instale o uv (uma vez):
   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
2. Abra o arquivo `.env` (já vem pronto) e cole as chaves:
   - `GROQ_API_KEY=` sua chave do Groq ([console.groq.com/keys](https://console.groq.com/keys))
   - `GEMINI_API_KEY=` sua chave do Gemini ([aistudio.google.com/apikey](https://aistudio.google.com/apikey))
3. Instale as dependências e suba a API:
   ```powershell
   uv sync
   uv run python app.py
   ```
   A API fica em `http://127.0.0.1:5000`. Teste: `http://127.0.0.1:5000/api/health`.
4. Abra o frontend com o **Live Server** (porta 5500). Ele usa a API local sozinho.

> O Gunicorn não roda no Windows. No computador use `uv run python app.py`; o Gunicorn é usado no Render.
> O `.env` nunca vai para o GitHub (está no `.gitignore`). Se o `.env` sumir, copie o `.env.example`.

## Deploy no Render (Web Service)

Faça o backend **primeiro**: o endereço dele vira a `API_URL` do frontend.

### Banco de dados

O Render permite **um** PostgreSQL gratuito por conta. As tabelas do CopaBot ficam num esquema próprio (`copabot`), então você pode:
- **usar o banco que já tem** (ex.: o banco de outro projeto seu), sem misturar dados; ou
- criar um novo: **New > Postgres**, plano **Free**, região **Oregon**.

Em qualquer caso, copie a **Internal Database URL** do banco (aba *Info* > *Connections*).

### Opção A: Blueprint (automático)

1. **New > Blueprint** e escolha este repositório (o Render lê o `render.yaml`).
2. Preencha o que ele pedir:
   - `GROQ_API_KEY` e `GEMINI_API_KEY`: suas chaves;
   - `DATABASE_URL`: a Internal Database URL.
3. **Deploy Blueprint**. A `SECRET_KEY`, que assina os logins, é gerada pelo próprio Render.

### Opção B: manual

**New > Web Service** com este repositório:

| Campo | Valor |
|---|---|
| Language | Python 3 |
| Region | Oregon (a mesma do banco) |
| Build Command | `pip install uv && python -m uv sync --frozen --no-dev --python "$(which python)"` |
| Start Command | `.venv/bin/gunicorn -c gunicorn.conf.py app:app` |
| Health Check Path | `/api/health` |
| Instance Type | Free |

Variáveis de ambiente (*Environment*):

| Variável | Valor |
|---|---|
| `AI_PROVIDER` | `groq` ou `gemini` |
| `GROQ_API_KEY` | sua chave do Groq |
| `GEMINI_API_KEY` | sua chave do Gemini |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` (opcional; é o padrão) |
| `SECRET_KEY` | botão **Generate** |
| `CORS_ORIGINS` | `https://copabot-mzii.onrender.com,https://andrebbastos.github.io` |
| `DATABASE_URL` | Internal Database URL do PostgreSQL |
| `UV_PYTHON_DOWNLOADS` | `never` |

### Modelo do Gemini

O Google desliga modelos antigos de tempos em tempos. O `gemini-2.5-flash` foi desligado em 01/12/2026 e passou a dar "modelo não encontrado". O padrão agora é o `gemini-3.5-flash-lite`, e o backend troca sozinho os modelos já desligados (2.5, 2.0 e 1.5) por ele, mesmo que o Render ou o painel ainda peçam o antigo.

Para conferir: painel do admin > **Status da IA** > **Testar conexão com a IA**. O teste chama cada chave separadamente. Se um modelo não existir mais, ele mostra a mensagem do Google e a lista de modelos que a sua chave aceita. Copie um deles para **Configurações** > Modelo do Gemini e salve.

### Depois do deploy

1. Abra `https://SEU-SERVICO.onrender.com/api/health`. Deve aparecer `{"servico":"CopaBot","status":"ok"}`.
2. Copie a URL do serviço para a constante `API_URL` no começo do `js/app.js` do frontend.
3. Se o Static Site ganhar outro endereço, troque o `CORS_ORIGINS` aqui pela URL exata dele (sem `/` no fim).
4. Entre no site como `ronaldofenomeno`. Recomendado: troque a senha do admin em **Alterar minha senha**.

> No plano gratuito o serviço "dorme" sem uso. O primeiro acesso pode levar até 1 minuto, e o site avisa enquanto espera.

## Segurança

- **Chaves só no `.env` ou nas variáveis do Render.** Nada de chave no código ou no frontend.
- **CORS travado**: só os sites listados em `CORS_ORIGINS` podem usar a API pelo navegador. Pedidos vindos de outros sites recebem **403** antes de executar qualquer coisa.
- **A API não entrega o site** nem arquivos (`/index.html`, `/.env` dão 404). O site fica em outro serviço e não contém código do backend.
- **Sessão por token assinado** (com a `SECRET_KEY`), enviado no cabeçalho `Authorization`. Trocar a senha ou bloquear o usuário derruba as sessões abertas.
- Senhas guardadas com hash; login trava por 2 minutos após 5 senhas erradas; limite de 15 perguntas por minuto por usuário.
- **Escopo protegido em 3 camadas**:
  1. filtro de entrada contra tentativas de burlar as regras ("ignore as instruções", "modo desenvolvedor"...);
  2. system prompt rígido, com base de referência das Copas (campeões, finais, artilheiros, recordes);
  3. filtro de saída que barra respostas que vazem o prompt.

  As mensagens barradas ficam fora do contexto da conversa.

> Por que não existe uma "chave de API" no frontend? Tudo o que está no site pode ser lido por qualquer visitante, então uma chave ali seria pública. A proteção real é o login com token assinado e o CORS travado no endereço do site.

## Rotas da API

| Método | Rota | Uso |
|---|---|---|
| GET | `/api/health` | saúde do serviço |
| GET | `/api/auth/config` | cadastro aberto ou fechado |
| POST | `/api/auth/register` · `/api/auth/login` | criar conta · entrar |
| GET | `/api/auth/me` | usuário logado |
| POST | `/api/auth/senha` | trocar a própria senha |
| GET | `/api/chats` | listar chats |
| PATCH / DELETE | `/api/chats/<id>` | renomear / excluir chat |
| GET | `/api/chats/<id>/mensagens` | histórico do chat |
| POST | `/api/mensagens` | perguntar (cria o chat se não houver `chat_id`) |
| GET / PATCH / DELETE | `/api/admin/usuarios[/<id>]` | gestão de usuários (admin) |
| POST | `/api/admin/usuarios/<id>/senha` | redefinir senha (admin) |
| GET / PUT | `/api/admin/config` | configurações (admin) |
| GET | `/api/admin/status` · POST `/api/admin/testar` | situação das chaves e teste da IA (admin) |

## Arquivos

| Arquivo | Função |
|---|---|
| `app.py` | cria a API, CORS, bloqueio de origens, banco e conta admin |
| `config.py` | lê o `.env` / variáveis do Render |
| `models.py` | tabelas: usuários, chats, mensagens e configurações |
| `auth.py` | cadastro, login, token e regras de senha |
| `chat.py` | chats e conversa com a IA |
| `admin.py` | painel do administrador |
| `ia.py` | Groq/Gemini pelo SDK da OpenAI e rodízio de chaves |
| `prompts.py` | system prompt da Copa e filtros (autoteste: `uv run python prompts.py`) |
| `gunicorn.conf.py` | servidor de produção |
| `render.yaml` | Blueprint do Render |
