"""
Logger compartilhado (Decisao 18 do DESIGN).

Caracteristicas:
- JSON estruturado em todas as saidas.
- Dois handlers em paralelo:
    1. HEC handler  -> manda evento pro Splunk via HTTP (batch + async).
    2. File handler -> grava JSON Lines em LOG_DIR/<component>.jsonl.
- Se HEC falhar, o arquivo ainda tem tudo. Em modo offline, so o arquivo.
- Use get_logger(component_name) pra obter um logger ja configurado.
- Para passar campos estruturados, passe via `extra={"fields": {...}}` OU
  use o helper `log.info("event_name", reminder_id=42, attempt=1)` que esse
  modulo expoe via LoggerAdapter.

Uso:
    from logger import get_logger
    log = get_logger("bot")
    log.info("reminder_fired", reminder_id=42, attempt_num=1)
    log.error("ami_originate_failed", reminder_id=42, error=str(e))

Schema do evento (Decisao 18):
    {
      "timestamp":  ISO 8601 com TZ,
      "level":      "INFO|WARNING|ERROR|...",
      "component":  "bot|tts|stt|scheduler|asterisk_bridge",
      "event":      nome curto do evento (string snake_case),
      "detail":     dict com tudo que veio em kwargs (reminder_id, etc),
      "message":    msg humana opcional (= event por padrao)
    }
"""
from __future__ import annotations

import hashlib
import json
import logging
import logging.handlers
import os
import queue
import threading
import time
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import config


# -----------------------------------------------------------------------------
# Formatter JSON
# -----------------------------------------------------------------------------
class JSONFormatter(logging.Formatter):
    """Formatter que produz uma linha JSON por record."""

    def __init__(self, component: str):
        super().__init__()
        self.component = component

    def format(self, record: logging.LogRecord) -> str:
        # campos extras passados via extra={"fields": {...}} ou via adapter
        fields: dict[str, Any] = {}
        extra_fields = getattr(record, "fields", None)
        if isinstance(extra_fields, dict):
            fields.update(extra_fields)

        # se houver excecao, anexa
        if record.exc_info:
            fields["exc"] = self.formatException(record.exc_info)

        # Masking PII opcional (M-05). No-op se LEMBRETE_MASK_PII nao setado.
        fields = _mask_fields_recursive(fields)

        ts = datetime.fromtimestamp(record.created, tz=config.TZ).isoformat()
        payload = {
            "timestamp": ts,
            "level": record.levelname,
            "component": self.component,
            "event": record.getMessage(),
            "detail": fields,
        }
        return json.dumps(payload, ensure_ascii=False, default=str)


# -----------------------------------------------------------------------------
# HEC Handler
# -----------------------------------------------------------------------------
class SplunkHECHandler(logging.Handler):
    """Manda eventos pro Splunk HEC de forma async (thread worker + queue).

    - Se a fila enche, faz drop_oldest (logger nunca pode bloquear o bot).
    - Falha silenciosa pro HEC (o arquivo eh o backup).
    - Sourcetype = _json (Decisao 17). 'event' do payload eh o JSON
      estruturado completo (objeto, nao string), pra Splunk indexar campos.
    """

    def __init__(
        self,
        hec_url: str,
        token: str,
        index: str,
        component: str,
        max_queue: int = 1000,
        flush_interval: float = 1.0,
        batch_size: int = 50,
    ):
        super().__init__()
        self.hec_url = hec_url
        self.token = token
        self.index = index
        self.component = component
        self.batch_size = batch_size
        self.flush_interval = flush_interval

        self._queue: queue.Queue[str] = queue.Queue(maxsize=max_queue)
        self._stop = threading.Event()
        # Contador de falhas pra log warning sem entrar em log loop
        self._fail_count = 0
        self._fail_logged_at = 0
        self._worker = threading.Thread(
            target=self._run, name=f"splunk-hec-{component}", daemon=True
        )
        self._worker.start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            # nao bloqueia: se cheia, dropa o mais antigo
            try:
                self._queue.put_nowait(line)
            except queue.Full:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(line)
                except queue.Full:
                    pass
        except Exception:
            self.handleError(record)

    def _run(self) -> None:
        while not self._stop.is_set():
            batch = self._drain(self.batch_size, timeout=self.flush_interval)
            if batch:
                self._send(batch)

        # flush final
        rest = self._drain(10_000, timeout=0)
        if rest:
            self._send(rest)

    def _drain(self, max_items: int, timeout: float) -> list[str]:
        items: list[str] = []
        end = time.monotonic() + max(timeout, 0)
        while len(items) < max_items:
            remaining = end - time.monotonic()
            if remaining <= 0 and items:
                break
            try:
                item = self._queue.get(timeout=max(remaining, 0.05) if not items else 0.01)
                items.append(item)
            except queue.Empty:
                if not items:
                    if self._stop.is_set():
                        return []
                    continue
                break
        return items

    def _send(self, batch: list[str]) -> None:
        # cada linha 'batch[i]' eh um JSON object completo (formatado por JSONFormatter)
        # HEC aceita multiplos eventos colados; cada um eh um objeto com 'event': {...}
        payload_lines = []
        for line in batch:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                # fallback: manda como texto
                obj = {"raw": line}
            hec_event = {
                "sourcetype": "_json",
                "index": self.index,
                "event": obj,
            }
            payload_lines.append(json.dumps(hec_event, ensure_ascii=False))
        body = ("\n".join(payload_lines)).encode("utf-8")

        req = urllib.request.Request(
            self.hec_url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Splunk {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                resp.read()
            # sucesso — reseta contador
            if self._fail_count > 0:
                # logger.warning entra de novo no proprio handler... mas como
                # so escrevemos em stderr/file pra mensagens vindas do logger
                # nomeado 'lembrete.logger', evitamos loop ao usar stderr
                # direto via print:
                import sys
                print(
                    f"[logger] HEC recovered after {self._fail_count} failures",
                    file=sys.stderr,
                )
                self._fail_count = 0
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
            # silencia logger normal pra nao entrar em log loop.
            # Mas avisa via stderr a cada 50 falhas (1 vez por minuto em batches
            # default de 50, ou + se queue empty).
            self._fail_count += 1
            if self._fail_count % 50 == 1:
                import sys
                print(
                    f"[logger] HEC failure #{self._fail_count}: {type(e).__name__}: {e}",
                    file=sys.stderr,
                )

    def close(self) -> None:
        self._stop.set()
        self._worker.join(timeout=3)
        super().close()


# -----------------------------------------------------------------------------
# PII masking opcional (mitigacao M-05 do security audit)
# -----------------------------------------------------------------------------
# Quando LEMBRETE_MASK_PII=true no .env, campos sensiveis sao mascarados nos
# logs (primeiros 30 chars + hash). Util pra compartilhar logs em troubleshooting
# sem vazar dados pessoais. Default: false (single-user local, sem necessidade).
_MASK_PII = os.getenv("LEMBRETE_MASK_PII", "").lower() in ("1", "true", "yes")
_PII_FIELDS = {
    "transcricao", "transcricao_final", "evento_descricao",
    "descricao_completa", "texto_audio", "user_text_preview",
    "raw_msg", "msg",
}


def _mask_value(value: Any, preview_chars: int = 30) -> str:
    """Retorna 'preview...HASH:abcd1234' (hash truncado 8 chars)."""
    s = str(value)
    if len(s) <= preview_chars:
        return s
    h = hashlib.sha256(s.encode("utf-8")).hexdigest()[:8]
    return f"{s[:preview_chars]}...HASH:{h}"


def _mask_fields_recursive(obj: Any) -> Any:
    """Aplica masking nos campos PII conhecidos, recursivamente em dicts/lists."""
    if not _MASK_PII:
        return obj
    if isinstance(obj, dict):
        return {
            k: (_mask_value(v) if k in _PII_FIELDS else _mask_fields_recursive(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_mask_fields_recursive(x) for x in obj]
    return obj


# -----------------------------------------------------------------------------
# Categorias de erro pra `error_category` em logs de erro
# -----------------------------------------------------------------------------
class ErrorCategory:
    NETWORK = "network"        # timeouts, DNS, socket
    LLM = "llm"                # Ollama down, JSON invalido
    STT = "stt"                # whisper falhou
    TTS = "tts"                # kokoro falhou
    DB = "db"                  # sqlite, integrity errors
    ASTERISK = "asterisk"      # AMI, originate
    TELEGRAM = "telegram"      # api telegram
    CONFIG = "config"          # .env mal preenchido
    PERMISSION = "permission"  # filesystem
    UNKNOWN = "unknown"


# -----------------------------------------------------------------------------
# Adapter pra .info("event", k=v) com binding contextual
# -----------------------------------------------------------------------------
class StructuredAdapter(logging.LoggerAdapter):
    """Permite log.info("event_name", reminder_id=1, attempt=2).

    Tambem suporta context binding:
        log_r = log.bind(reminder_id=42, event_id=10)
        log_r.info("foo", bar=1)
        # eh equivalente a log.info("foo", bar=1, reminder_id=42, event_id=10)
    """

    def __init__(self, logger, extra=None, bound_fields=None):
        super().__init__(logger, extra or {})
        self._bound = dict(bound_fields or {})

    def bind(self, **fields) -> "StructuredAdapter":
        """Retorna NOVO adapter com fields fixos. Composivel:
            log.bind(reminder_id=42).bind(attempt=1).info("foo")
        """
        merged = {**self._bound, **fields}
        return StructuredAdapter(self.logger, extra=self.extra, bound_fields=merged)

    def process(self, msg, kwargs):
        # extrai campos passados como kwargs (k=v) -> extra.fields
        extra_fields = kwargs.pop("fields", None) or {}
        reserved = {"exc_info", "stack_info", "stacklevel", "extra"}
        struct: dict[str, Any] = {}
        for k in list(kwargs.keys()):
            if k not in reserved:
                struct[k] = kwargs.pop(k)
        if extra_fields:
            struct.update(extra_fields)
        # Bound fields tem prioridade BAIXA (call-site sobrescreve)
        merged = {**self._bound, **struct}
        extra = kwargs.setdefault("extra", {})
        extra["fields"] = {**(extra.get("fields") or {}), **merged}
        return msg, kwargs


# -----------------------------------------------------------------------------
# Bootstrap
# -----------------------------------------------------------------------------
_configured: dict[str, StructuredAdapter] = {}


def get_logger(component: str) -> StructuredAdapter:
    """Retorna um logger configurado pra um componente.

    Idempotente: chamadas repetidas com o mesmo nome retornam o mesmo objeto.
    """
    if component in _configured:
        return _configured[component]

    logger = logging.getLogger(f"lembrete.{component}")
    logger.setLevel(getattr(logging, config.LOG_LEVEL, logging.INFO))
    logger.propagate = False

    formatter = JSONFormatter(component)

    # 1) File handler (sempre ativo)
    config.ensure_dirs()
    log_path = config.LOG_DIR / f"{component}.jsonl"
    fh = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
        encoding="utf-8",
    )
    fh.setFormatter(formatter)
    logger.addHandler(fh)

    # 2) Stderr handler (modo dev / systemd journal)
    sh = logging.StreamHandler()
    sh.setFormatter(formatter)
    logger.addHandler(sh)

    # 3) HEC handler (se configurado)
    if config.SPLUNK_HEC_TOKEN and config.SPLUNK_HEC_URL:
        hec = SplunkHECHandler(
            hec_url=config.SPLUNK_HEC_URL,
            token=config.SPLUNK_HEC_TOKEN,
            index=config.SPLUNK_INDEX,
            component=component,
        )
        hec.setFormatter(formatter)
        logger.addHandler(hec)

    adapter = StructuredAdapter(logger, extra={})
    _configured[component] = adapter
    return adapter


# -----------------------------------------------------------------------------
# Self-test
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    import os
    import sys

    # Modo standalone: gera 5 eventos de teste pro componente "manual_test"
    log = get_logger("manual_test")
    log.info("logger_initialized", path=str(config.LOG_DIR / "manual_test.jsonl"))
    log.info("reminder_fired", reminder_id=42, attempt_num=1)
    log.warning("ami_slow_response", elapsed_ms=2300, reminder_id=42)
    log.error("ami_originate_failed", reminder_id=42, error="connection refused")
    try:
        1 / 0
    except ZeroDivisionError:
        log.exception("zero_division_demo", context="self-test")

    print(f"\nArquivo gerado: {config.LOG_DIR / 'manual_test.jsonl'}")
    print(f"HEC config: url={config.SPLUNK_HEC_URL!r}, token_set={bool(config.SPLUNK_HEC_TOKEN)}")
    # Aguarda flush do HEC worker
    time.sleep(2)
    print("ok.")
