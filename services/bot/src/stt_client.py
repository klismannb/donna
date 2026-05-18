"""
Cliente HTTP do servico STT (faster-whisper).

API publica:
    transcribe_file(path: str | Path) -> dict
        retorna {"text": "...", "language": "pt", "duration": float, ...}
"""
from __future__ import annotations

import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import config
from logger import get_logger

log = get_logger("stt_client")


class STTError(RuntimeError):
    pass


def _build_multipart(audio_bytes: bytes, filename: str = "audio.wav") -> tuple[bytes, str]:
    """Constroi corpo multipart/form-data manualmente (sem deps externas)."""
    boundary = f"----lembretebot{uuid.uuid4().hex}"
    mime, _ = mimetypes.guess_type(filename)
    mime = mime or "audio/wav"

    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(
        f'Content-Disposition: form-data; name="audio"; filename="{filename}"\r\n'.encode("utf-8")
    )
    body.extend(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
    body.extend(audio_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    content_type = f"multipart/form-data; boundary={boundary}"
    return bytes(body), content_type


def transcribe(audio_bytes: bytes, filename: str = "audio.wav", timeout: int = 120) -> dict:
    """POST /transcribe com upload multipart."""
    url = config.STT_URL.rstrip("/") + "/transcribe"
    body, content_type = _build_multipart(audio_bytes, filename=filename)

    log.info("stt_transcribe_start", bytes=len(audio_bytes), filename=filename)

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": content_type},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        log.error("stt_http_error", status=e.code, reason=str(e.reason))
        raise STTError(f"STT retornou HTTP {e.code}: {e.reason}") from e
    except urllib.error.URLError as e:
        log.error("stt_unreachable", url=url, error=str(e))
        raise STTError(f"STT nao respondeu em {url}: {e}") from e
    except TimeoutError as e:
        log.error("stt_timeout", timeout=timeout)
        raise STTError(f"STT timeout apos {timeout}s") from e

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise STTError(f"STT retornou JSON invalido: {e}") from e

    log.info(
        "stt_transcribe_ok",
        text_chars=len(data.get("text") or ""),
        language=data.get("language"),
        duration=data.get("duration"),
    )
    return data


def transcribe_file(path: Path | str, timeout: int = 120) -> dict:
    """Le um arquivo WAV/audio do disco e transcreve."""
    path = Path(path)
    if not path.exists():
        raise STTError(f"arquivo nao encontrado: {path}")
    return transcribe(path.read_bytes(), filename=path.name, timeout=timeout)


# -----------------------------------------------------------------------------
# Self-test
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Uso: python stt_client.py caminho/para/audio.wav")
        sys.exit(1)
    result = transcribe_file(sys.argv[1])
    print(json.dumps(result, ensure_ascii=False, indent=2))
