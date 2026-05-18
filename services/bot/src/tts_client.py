"""
Cliente HTTP do servico TTS (Kokoro).

API publica:
    synthesize(text: str, voice: str | None = None) -> bytes   # WAV 8kHz mono
    save_reminder_wav(reminder_id: int, text: str) -> Path     # salva no AUDIO_DIR

Decisao 15: WAV pre-gerado no cadastro. Asterisk faz Playback do arquivo,
sem latencia. Reusa pra todas as 3 tentativas.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

import config
from logger import get_logger

log = get_logger("tts_client")


class TTSError(RuntimeError):
    pass


def synthesize(text: str, voice: Optional[str] = None, timeout: int = 60) -> bytes:
    """Chama POST /synthesize e retorna o WAV (bytes)."""
    url = config.TTS_URL.rstrip("/") + "/synthesize"
    payload = {"text": text}
    if voice:
        payload["voice"] = voice
    body = json.dumps(payload).encode("utf-8")

    log.info("tts_synthesize_start", chars=len(text), voice=voice or "default")

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            wav = resp.read()
    except urllib.error.HTTPError as e:
        log.error("tts_http_error", status=e.code, reason=str(e.reason))
        raise TTSError(f"TTS retornou HTTP {e.code}: {e.reason}") from e
    except urllib.error.URLError as e:
        log.error("tts_unreachable", url=url, error=str(e))
        raise TTSError(f"TTS nao respondeu em {url}: {e}") from e
    except TimeoutError as e:
        log.error("tts_timeout", timeout=timeout)
        raise TTSError(f"TTS timeout apos {timeout}s") from e

    log.info("tts_synthesize_ok", wav_bytes=len(wav))
    return wav


def save_reminder_wav(reminder_id: int, text: str, voice: Optional[str] = None) -> Path:
    """Sintetiza e salva o WAV em AUDIO_DIR/reminder_<id>.wav.

    Retorna o Path do arquivo salvo. AUDIO_DIR aponta pra
    /var/lib/asterisk/sounds/lembrete/ por default (acessivel pelo Asterisk).

    O bot precisa ter permissao de escrita nesse diretorio. Veja:
      sudo chgrp $USER /var/lib/asterisk/sounds/lembrete/
      sudo chmod 775 /var/lib/asterisk/sounds/lembrete/
    """
    wav = synthesize(text, voice=voice)
    config.AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    path = config.AUDIO_DIR / f"reminder_{reminder_id}.wav"
    path.write_bytes(wav)
    log.info("reminder_wav_saved", reminder_id=reminder_id, path=str(path), bytes=len(wav))
    return path


def delete_reminder_wav(reminder_id: int) -> bool:
    """Apaga o WAV (chamado quando o evento acaba/eh cancelado)."""
    path = config.AUDIO_DIR / f"reminder_{reminder_id}.wav"
    if path.exists():
        path.unlink()
        log.info("reminder_wav_deleted", reminder_id=reminder_id)
        return True
    return False


# -----------------------------------------------------------------------------
# Self-test
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    import sys

    text = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else (
        "Lembrete: teste do cliente TTS, na sexta-feira, dia 17 de maio."
    )
    out = Path("/tmp/tts-client-test.wav")
    wav = synthesize(text)
    out.write_bytes(wav)
    print(f"OK: salvo em {out} ({len(wav)} bytes)")
