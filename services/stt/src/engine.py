"""
Engine STT via faster-whisper.

API publica:
    transcribe(audio_bytes: bytes, language: str = "pt") -> dict
        retorna {"text": "...", "language": "pt", "duration": 5.2, "segments": N}

Modelo: small (multilingue, ~500MB). Tradeoff: qualidade decente em PT-BR e
roda em CPU em 1-3s por clip de 5-30s usando int8 quantization.
"""
from __future__ import annotations

import io
import logging
import os
import tempfile
import time
from threading import Lock
from typing import Optional

log = logging.getLogger("stt.engine")

_model = None
_model_lock = Lock()

DEFAULT_LANGUAGE = "pt"
MODEL_SIZE = os.getenv("WHISPER_MODEL", "small")
DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")


def _get_model():
    """Retorna instancia singleton do WhisperModel (lazy load).

    Primeira chamada baixa o modelo (~500MB pra 'small'). Subsequentes
    sao instantaneas.
    """
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                log.info(
                    "loading whisper model | size=%s | device=%s | compute_type=%s",
                    MODEL_SIZE, DEVICE, COMPUTE_TYPE,
                )
                t0 = time.monotonic()
                # Import tardio: faster-whisper puxa CTranslate2 (~50MB)
                from faster_whisper import WhisperModel
                _model = WhisperModel(
                    MODEL_SIZE, device=DEVICE, compute_type=COMPUTE_TYPE
                )
                log.info("whisper loaded in %.1fs", time.monotonic() - t0)
    return _model


def transcribe(
    audio_bytes: bytes,
    language: Optional[str] = DEFAULT_LANGUAGE,
    beam_size: int = 5,
    vad_filter: bool = True,
) -> dict:
    """Transcreve audio (qualquer formato suportado por ffmpeg).

    Args:
        audio_bytes: conteudo do arquivo de audio (WAV, MP3, OGG, etc).
        language: codigo do idioma ISO 639-1 ("pt" padrao). None = auto-detect.
        beam_size: beam search width. 5 eh o padrao do faster-whisper.
        vad_filter: aplica filtro de Voice Activity Detection antes de transcrever.
            Util pra clips com silencio inicial/final (caso Asterisk Record).

    Returns:
        dict com text, language, duration, language_probability, segments_count.
    """
    if not audio_bytes:
        raise ValueError("audio vazio")

    model = _get_model()

    # faster-whisper aceita path ou file-like. Usamos NamedTemporaryFile
    # pra suportar varios formatos sem decodificar manualmente.
    with tempfile.NamedTemporaryFile(suffix=".audio", delete=True) as tmp:
        tmp.write(audio_bytes)
        tmp.flush()

        log.info(
            "transcribe start | bytes=%d | language=%s | vad=%s",
            len(audio_bytes), language, vad_filter,
        )
        t0 = time.monotonic()

        segments_iter, info = model.transcribe(
            tmp.name,
            language=language,
            beam_size=beam_size,
            vad_filter=vad_filter,
        )

        # `segments_iter` eh um generator — consumimos pra forcar a transcricao
        segments = list(segments_iter)

    full_text = " ".join(s.text.strip() for s in segments).strip()
    elapsed = time.monotonic() - t0
    duration = info.duration or 0.0
    rtf = elapsed / duration if duration > 0 else 0.0

    result = {
        "text": full_text,
        "language": info.language,
        "language_probability": info.language_probability,
        "duration": duration,
        "segments_count": len(segments),
        "elapsed_sec": round(elapsed, 2),
        "rtf": round(rtf, 2),
    }
    log.info(
        "transcribe ok | text_chars=%d | lang=%s (%.2f) | dur=%.2fs | "
        "elapsed=%.2fs | RTF=%.2f",
        len(full_text), info.language, info.language_probability or 0.0,
        duration, elapsed, rtf,
    )
    return result


# -----------------------------------------------------------------------------
# Self-test
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    import json
    import sys

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(name)s | %(message)s")

    if len(sys.argv) < 2:
        print("Uso: python engine.py caminho/para/audio.wav")
        sys.exit(1)

    path = sys.argv[1]
    with open(path, "rb") as f:
        audio = f.read()

    result = transcribe(audio)
    print(json.dumps(result, ensure_ascii=False, indent=2))
