"""
Conexão com as IAs generativas (Groq e Gemini) usando o SDK da OpenAI.

Rodízio de chaves ("slots"):
- Cada chave configurada vira um slot. O provedor principal (AI_PROVIDER ou o escolhido pelo admin)
  é tentado primeiro; o outro fica de reserva.
- Se um slot recebe limite de uso (429), erro de chave, falha de rede ou avisa que está quase sem
  tokens (cabeçalhos x-ratelimit do Groq), ele entra em pausa e o próximo assume.
- Como o histórico da conversa é enviado inteiro a cada pergunta, a troca é invisível para o usuário.
"""
import logging
import re
import threading
import time
from dataclasses import dataclass

from openai import APIConnectionError, APIStatusError, OpenAI

from config import Config

log = logging.getLogger("copabot.ia")

POUCOS_TOKENS = 1500     # abaixo disso (por minuto) o Groq é poupado até a cota renovar
POUCAS_REQUISICOES = 2   # idem para o número de requisições


class IAIndisponivel(Exception):
    """Nenhum provedor conseguiu responder agora."""

    def __init__(self, mensagem: str, retry_after: int | None = None):
        super().__init__(mensagem)
        self.retry_after = retry_after


@dataclass
class Slot:
    provedor: str          # "groq" ou "gemini"
    chave: str
    cliente: OpenAI
    pausa_ate: float = 0.0
    ultimo_erro: str = ""
    respostas: int = 0

    @property
    def mascara(self) -> str:
        return self.chave[:4] + "…" + self.chave[-4:] if len(self.chave) > 10 else "…"


def _criar_slots() -> list[Slot]:
    slots = []
    for provedor, chaves, url in (("groq", Config.GROQ_API_KEYS, Config.GROQ_BASE_URL),
                                  ("gemini", Config.GEMINI_API_KEYS, Config.GEMINI_BASE_URL)):
        for chave in chaves:
            # max_retries=0: nós mesmos decidimos quando trocar de chave
            slots.append(Slot(provedor, chave, OpenAI(api_key=chave, base_url=url, max_retries=0, timeout=Config.AI_TIMEOUT)))
    return slots


SLOTS = _criar_slots()
_trava = threading.Lock()


# ----------------------------------------------------------------------------- utilidades
def _segundos(texto: str | None) -> float | None:
    """Converte '7.5s', '1m26.4s', '960ms', '2h' ou '30' em segundos."""
    if not texto:
        return None
    texto = str(texto).strip()
    try:
        return float(texto)
    except ValueError:
        pass
    total, achou = 0.0, False
    for valor, unidade in re.findall(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", texto):
        achou = True
        total += float(valor) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unidade]
    return total if achou else None


def _pausar(slot: Slot, segundos: float, motivo: str) -> None:
    with _trava:
        slot.pausa_ate = max(slot.pausa_ate, time.time() + segundos)
        slot.ultimo_erro = motivo
    log.warning("Slot %s %s em pausa por %.0fs: %s", slot.provedor, slot.mascara, segundos, motivo)


def _checar_cota(slot: Slot, cabecalhos) -> None:
    """Troca de chave ANTES de acabar: lê os cabeçalhos de limite que o Groq devolve."""
    try:
        tokens = cabecalhos.get("x-ratelimit-remaining-tokens")
        reqs = cabecalhos.get("x-ratelimit-remaining-requests")
        if tokens is not None and float(tokens) < POUCOS_TOKENS:
            _pausar(slot, _segundos(cabecalhos.get("x-ratelimit-reset-tokens")) or 30, "tokens por minuto quase no fim")
        elif reqs is not None and float(reqs) < POUCAS_REQUISICOES:
            _pausar(slot, _segundos(cabecalhos.get("x-ratelimit-reset-requests")) or 60, "requisições quase no fim")
    except (TypeError, ValueError):
        pass


def _resumo_erro(texto: str) -> str:
    """Trecho curto da mensagem do provedor para o painel do admin, sem nada que pareça uma chave."""
    texto = re.sub(r"[A-Za-z0-9_\-.]{24,}", "…", texto)
    return " ".join(texto.split())[:160]


def _texto_do_erro(erro: APIStatusError) -> str:
    """Mensagem do provedor. O Gemini manda o erro dentro de uma lista, que o SDK não lê."""
    corpo = getattr(erro, "body", None)
    if isinstance(corpo, list) and corpo:
        corpo = corpo[0]
    if isinstance(corpo, dict):
        detalhe = corpo.get("error") if isinstance(corpo.get("error"), dict) else corpo
        if detalhe.get("message"):
            return str(detalhe["message"])
    return str(getattr(erro, "message", "") or erro)


def _tratar_erro_http(slot: Slot, erro: APIStatusError, modelo: str) -> None:
    """Decide por quanto tempo a chave descansa conforme o erro."""
    status = erro.status_code
    texto = _texto_do_erro(erro)[:300]
    if status == 429:
        espera = _segundos(erro.response.headers.get("retry-after"))
        if espera is None:
            achado = re.search(r"(?:try again in|retry in|retrydelay)\W*([0-9][0-9.hms ]*)", texto, re.I)
            espera = _segundos(achado.group(1)) if achado else None
        diario = re.search(r"per day|\bTPD\b|\bRPD\b|daily|quota", texto, re.I)
        _pausar(slot, espera or (600 if diario else 60), "limite de uso atingido" + (" (cota diária)" if diario else ""))
    elif status in (401, 403):
        _pausar(slot, 3600, f"chave inválida ou sem permissão ({_resumo_erro(texto)})")
    elif status == 404:
        _pausar(slot, 600, f"modelo '{modelo}' não encontrado ({_resumo_erro(texto)})")
    elif status == 413:
        slot.ultimo_erro = "conversa grande demais para este provedor"   # sem pausa: só passa a vez
    elif status >= 500:
        _pausar(slot, 20, f"instabilidade no provedor ({status})")
    else:
        slot.ultimo_erro = f"erro {status}: {_resumo_erro(texto)}"
    log.warning("Falha no %s (%s): %s %s", slot.provedor, slot.mascara, status, texto)


def _parametros(slot: Slot, modelo: str, mensagens: list[dict], temperatura: float) -> dict:
    params = {
        "model": modelo,
        "messages": mensagens,
        "temperature": temperatura,
        "max_tokens": Config.GROQ_MAX_TOKENS if slot.provedor == "groq" else Config.GEMINI_MAX_TOKENS,
    }
    # Modelos que "pensam" antes de responder: esforço baixo deixa tudo mais rápido e barato
    if modelo.startswith("openai/gpt-oss") or slot.provedor == "gemini":
        params["reasoning_effort"] = "low"
    return params


# ----------------------------------------------------------------------------- função principal
def ordem_dos_slots(principal: str) -> list[Slot]:
    agora = time.time()
    ordenados = [s for s in SLOTS if s.provedor == principal] + [s for s in SLOTS if s.provedor != principal]
    return [s for s in ordenados if s.pausa_ate <= agora]


def responder(mensagens: list[dict], cfg: dict) -> tuple[str, str, str]:
    """Envia a conversa para a IA e devolve (resposta, provedor, modelo). Troca de chave sozinho."""
    if not SLOTS:
        raise IAIndisponivel("A IA ainda não foi configurada. O administrador precisa informar "
                             "GROQ_API_KEY ou GEMINI_API_KEY no arquivo .env.")
    candidatos = ordem_dos_slots(cfg["provider"])
    if not candidatos:
        espera = max(1, int(min(s.pausa_ate for s in SLOTS) - time.time()))
        raise IAIndisponivel(f"O CopaBot está com muita demanda agora. Tente de novo em {espera} segundos.", espera)

    for slot in candidatos:
        modelo = cfg["groq_model"] if slot.provedor == "groq" else cfg["gemini_model"]
        params = _parametros(slot, modelo, mensagens, cfg["temperature"])
        for _ in range(2):   # 2ª volta só acontece se o modelo não aceitar "reasoning_effort"
            try:
                bruto = slot.cliente.chat.completions.with_raw_response.create(**params)
                resposta = bruto.parse()
                _checar_cota(slot, bruto.headers)
                texto = (resposta.choices[0].message.content or "").strip() if resposta.choices else ""
                texto = re.sub(r"<think>.*?</think>", "", texto, flags=re.S).strip()
                if not texto:
                    slot.ultimo_erro = "resposta vazia"
                    break
                with _trava:
                    slot.respostas += 1
                    if slot.pausa_ate <= time.time():
                        slot.ultimo_erro = ""
                return texto, slot.provedor, modelo
            except APIStatusError as erro:
                if erro.status_code == 400 and "reasoning" in str(erro).lower() and "reasoning_effort" in params:
                    params.pop("reasoning_effort")
                    continue
                _tratar_erro_http(slot, erro, modelo)
                break
            except APIConnectionError as erro:   # inclui timeout
                _pausar(slot, 20, "sem conexão ou tempo esgotado")
                log.warning("Conexão falhou com %s: %s", slot.provedor, erro)
                break
            except Exception:                    # qualquer imprevisto: registra e passa para o próximo
                log.exception("Erro inesperado no %s", slot.provedor)
                _pausar(slot, 10, "erro inesperado")
                break

    raise IAIndisponivel("O CopaBot não conseguiu responder agora. Tente de novo em alguns segundos.", 15)


def _modelos_disponiveis(slot: Slot) -> list[str]:
    """Modelos de texto que esta chave enxerga (ajuda o admin a trocar um modelo aposentado)."""
    try:
        nomes = [m.id.removeprefix("models/") for m in slot.cliente.models.list()]
    except Exception:   # nem todo provedor ou chave permite listar
        return []
    ignorar = ("tts", "image", "audio", "live", "embedding", "whisper", "guard", "vision", "native", "robotics")
    nomes = [n for n in nomes if not any(x in n for x in ignorar)]
    if slot.provedor == "gemini":
        nomes = [n for n in nomes if n.startswith("gemini") and ("flash" in n or "pro" in n)]
    return sorted(nomes, reverse=True)[:12]


def testar_slots(cfg: dict) -> list[dict]:
    """Faz uma pergunta mínima a CADA chave, mesmo às que estão em pausa, para o admin ver qual funciona."""
    mensagens = [{"role": "system", "content": "Responda apenas com a palavra OK."},
                 {"role": "user", "content": "Teste de conexão."}]
    resultados = []
    for slot in SLOTS:
        modelo = cfg["groq_model"] if slot.provedor == "groq" else cfg["gemini_model"]
        item = {"provedor": slot.provedor, "chave": slot.mascara, "modelo": modelo, "ok": False}
        params = _parametros(slot, modelo, mensagens, 0.0)
        inicio = time.time()
        try:
            try:
                resposta = slot.cliente.chat.completions.create(**params)
            except APIStatusError as erro:   # modelo que não aceita "reasoning_effort": tenta sem ele
                if not (erro.status_code == 400 and "reasoning" in str(erro).lower()):
                    raise
                params.pop("reasoning_effort", None)
                resposta = slot.cliente.chat.completions.create(**params)
            texto = (resposta.choices[0].message.content or "").strip() if resposta.choices else ""
            item.update(ok=True, ms=int((time.time() - inicio) * 1000), resposta=texto[:40])
            with _trava:                     # funcionou: a chave sai da pausa
                slot.pausa_ate = 0.0
                slot.ultimo_erro = ""
        except APIStatusError as erro:
            _tratar_erro_http(slot, erro, modelo)
            item["erro"] = slot.ultimo_erro or f"erro {erro.status_code}"
            if erro.status_code == 404:
                item["modelos_disponiveis"] = _modelos_disponiveis(slot)
        except APIConnectionError:
            _pausar(slot, 20, "sem conexão ou tempo esgotado")
            item["erro"] = slot.ultimo_erro
        except Exception:
            log.exception("Erro inesperado ao testar o %s", slot.provedor)
            item["erro"] = "erro inesperado (veja os logs do servidor)"
        resultados.append(item)
    return resultados


def status_slots() -> list[dict]:
    """Situação de cada chave (para o painel do admin)."""
    agora = time.time()
    return [{
        "provedor": s.provedor,
        "chave": s.mascara,
        "status": "em pausa" if s.pausa_ate > agora else "ativa",
        "pausa_segundos": max(0, int(s.pausa_ate - agora)),
        "ultimo_erro": s.ultimo_erro,
        "respostas": s.respostas,
    } for s in SLOTS]
