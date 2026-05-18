"""
Cliente LLM via Ollama HTTP API (Decisao 25 revisada — pivot pra Ollama).

Historia da decisao:
  v1 (inicial): SDK `anthropic` + API key. Rejeitada porque usuario nao
                quer pagar API credits.
  v2: subprocess `claude --print`. Rejeitada porque `claude --print` rota
      via API (creditos) e nao via subscription Max, mesmo com PTY. Comportamento
      inconsistente / quebrado em 2026-05-16.
  v3 (atual): Ollama local. Modelo PT-BR (llama3.1:8b ou qwen2.5:7b) rodando
              em container Docker. Zero custo, zero rede, zero dependencia
              de Anthropic.

API do Ollama: POST /api/generate
  Request:  {"model": "...", "prompt": "...", "stream": false, "options": {...}}
  Response: {"response": "...", "done": true, ...}

Uso:
    from llm_client import call_llm, call_llm_json
    texto = call_llm("Diga olá")
    obj = call_llm_json('Devolva {"ok":true}')
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Optional

import config
from logger import get_logger

log = get_logger("llm_client")


class LLMError(RuntimeError):
    """Erro generico ao invocar o LLM."""


class LLMNotReachable(LLMError):
    """Ollama nao respondeu (down, errado URL, etc.)."""


class LLMTimeout(LLMError):
    """Tempo limite excedido."""


class LLMJSONError(LLMError):
    """Resposta nao eh JSON valido."""

    def __init__(self, message: str, raw_output: str):
        super().__init__(message)
        self.raw_output = raw_output


# Configuracao do modelo (sobreescrevivel via env)
DEFAULT_MODEL = "llama3.1:8b"


# Padroes pra limpar cercas e prefixos de modelos
_MARKDOWN_FENCE = re.compile(
    r"^\s*```(?:json|JSON)?\s*\n?(.*?)\n?```\s*$", re.DOTALL
)
# Alguns modelos prefixam com "Aqui esta o JSON:" etc.
# Aceita qualquer coisa antes do primeiro { que abre objeto.
_LEADING_PREFIX = re.compile(r"^[^\{\[]*([\{\[])", re.DOTALL)


def _ollama_url(path: str = "/api/generate") -> str:
    base = config.OLLAMA_URL.rstrip("/")
    return f"{base}{path}"


def _ollama_model() -> str:
    return config.OLLAMA_MODEL or DEFAULT_MODEL


def call_llm(prompt: str, timeout: int = 120, temperature: float = 0.1) -> str:
    """Chama Ollama /api/generate e retorna a resposta como string.

    Levanta LLMError (ou subclasses) em caso de falha.
    """
    model = _ollama_model()
    url = _ollama_url("/api/generate")
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": 1024,  # max tokens de saida
        },
    }
    body = json.dumps(payload).encode("utf-8")

    log.info("llm_call_start", model=model, prompt_chars=len(prompt), timeout=timeout)

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.URLError as e:
        log.error("llm_unreachable", url=url, error=str(e))
        raise LLMNotReachable(
            f"Ollama nao respondeu em {url}: {e}. "
            f"Cheque se o container 'lembrete-ollama' esta rodando."
        ) from e
    except TimeoutError as e:
        log.error("llm_timeout", timeout=timeout)
        raise LLMTimeout(f"timeout apos {timeout}s") from e

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        log.error("llm_response_invalid_json", preview=raw[:300])
        raise LLMError(f"Ollama retornou JSON invalido: {e}") from e

    output = (data.get("response") or "").strip()
    if not output:
        log.error("llm_response_empty", raw_keys=list(data.keys()))
        raise LLMError("Ollama retornou resposta vazia")

    log.info(
        "llm_call_ok",
        output_chars=len(output),
        eval_count=data.get("eval_count"),
        eval_duration_ms=(data.get("eval_duration", 0) // 1_000_000),
    )
    return output


def _strip_decorations(text: str) -> str:
    """Remove cercas markdown e prefixos antes do primeiro { ou [."""
    s = text.strip()
    m = _MARKDOWN_FENCE.match(s)
    if m:
        s = m.group(1).strip()
    # Remove "Aqui esta o JSON:" etc antes do {
    m2 = _LEADING_PREFIX.match(s)
    if m2:
        # mantem do primeiro { ou [ em diante
        s = s[m2.start(1):]
    # Remove qualquer texto depois do ultimo } ou ]
    # (Modelos as vezes adicionam comentarios depois)
    last_close = max(s.rfind("}"), s.rfind("]"))
    if last_close > 0:
        s = s[: last_close + 1]
    return s.strip()


def call_llm_json(prompt: str, timeout: int = 120) -> dict[str, Any]:
    """Chama o LLM esperando JSON valido. Limpa decoracoes comuns."""
    raw = call_llm(prompt, timeout=timeout, temperature=0.0)
    cleaned = _strip_decorations(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        log.error(
            "llm_json_invalid",
            raw_preview=raw[:300],
            cleaned_preview=cleaned[:300],
        )
        raise LLMJSONError(
            f"resposta nao eh JSON valido: {e.msg} (pos {e.pos})", raw_output=raw
        ) from e
    if not isinstance(data, dict):
        log.warning("llm_json_not_object", got=type(data).__name__)
    return data


def check_health() -> bool:
    """Retorna True se Ollama responder no health endpoint."""
    try:
        req = urllib.request.Request(
            _ollama_url("/api/tags"), method="GET"
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def list_models() -> list[str]:
    """Lista modelos disponiveis no Ollama."""
    req = urllib.request.Request(_ollama_url("/api/tags"), method="GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [m["name"] for m in data.get("models", [])]


# -----------------------------------------------------------------------------
# Self-test
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    print(f"Ollama URL: {_ollama_url()}")
    print(f"Modelo: {_ollama_model()}")
    print()

    print(">>> Health check")
    if not check_health():
        print("FAIL: Ollama nao respondeu. Suba com:")
        print("  cd infra && docker compose up -d ollama")
        print("E baixe o modelo:")
        print(f"  docker exec lembrete-ollama ollama pull {_ollama_model()}")
        raise SystemExit(1)
    print("OK")
    print()

    print(">>> Modelos disponiveis:")
    for m in list_models():
        print(f"  - {m}")
    print()

    print(">>> Teste 1: texto simples")
    out = call_llm("Responda apenas com a palavra 'pong'. Nada mais.")
    print(f"Output: {out!r}")
    print()

    print(">>> Teste 2: JSON estruturado")
    obj = call_llm_json(
        'Devolva APENAS este JSON, sem markdown nem comentarios, sem texto antes ou depois: '
        '{"status":"ok","numero":42}'
    )
    print(f"Parsed: {obj}")
    print()

    print(">>> Teste 3: JSON dentro de cerca markdown (vai limpar)")
    obj = call_llm_json(
        'Devolva o seguinte JSON DENTRO de uma cerca de codigo markdown ```json:\n'
        '{"foi":true,"valor":7}'
    )
    print(f"Parsed: {obj}")
    print()

    print("OK: todos os testes passaram.")
