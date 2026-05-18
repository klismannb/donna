"""
Engine TTS via Kokoro (PT-BR).

A API publica eh:
    synthesize(text: str, voice: str = DEFAULT_VOICE) -> bytes  # WAV 8kHz 16-bit mono

Saida em 8 kHz 16-bit mono PCM linear (formato esperado por Asterisk Playback).
Kokoro emite 24 kHz float32; resampleamos com scipy + serializamos com soundfile.

Vozes PT-BR disponiveis no Kokoro (lang_code 'p'):
    pf_dora     -- feminina, recomendada como default (mais natural)
    pm_alex     -- masculina
(Lista pode mudar entre releases do modelo. Se a voz nao existir, KPipeline
levanta erro descritivo.)
"""
from __future__ import annotations

import io
import logging
import os
import time
from threading import Lock

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

log = logging.getLogger("tts.engine")

# Lazy import: KPipeline puxa torch (~1.5s startup). Importamos so quando preciso.
_pipeline = None
_pipeline_lock = Lock()

DEFAULT_VOICE = os.getenv("TTS_DEFAULT_VOICE", "pf_dora")
LANG_CODE = "p"        # "p" = portugues brasileiro no Kokoro
SOURCE_SR = 24000      # Kokoro emite 24 kHz
TARGET_SR = 8000       # Asterisk Playback default eh 8 kHz


def _get_pipeline():
    """Retorna instancia singleton da pipeline Kokoro PT-BR (lazy)."""
    global _pipeline
    if _pipeline is None:
        with _pipeline_lock:
            if _pipeline is None:
                log.info("loading kokoro pipeline (lang_code=%s)", LANG_CODE)
                t0 = time.monotonic()
                from kokoro import KPipeline
                _pipeline = KPipeline(lang_code=LANG_CODE)
                log.info("kokoro loaded in %.1fs", time.monotonic() - t0)
    return _pipeline


def _resample(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Resample preservando qualidade aceitavel (polyphase)."""
    if src_sr == dst_sr:
        return audio
    from math import gcd
    g = gcd(src_sr, dst_sr)
    up = dst_sr // g
    down = src_sr // g
    return resample_poly(audio, up, down)


def _to_pcm16(audio_float: np.ndarray) -> np.ndarray:
    """Converte float32 [-1, 1] pra int16."""
    # clip pra evitar wraparound
    audio_float = np.clip(audio_float, -1.0, 1.0)
    return (audio_float * 32767.0).astype(np.int16)


def synthesize(text: str, voice: str | None = None) -> bytes:
    """Sintetiza `text` na `voice` PT-BR e retorna WAV (8 kHz, 16-bit, mono).

    Levanta RuntimeError em falha do modelo, ValueError em entrada invalida.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("text vazio")

    voice = voice or DEFAULT_VOICE
    log.info("synthesize start | voice=%s | chars=%d", voice, len(text))
    t0 = time.monotonic()

    pipe = _get_pipeline()

    # KPipeline retorna um gerador de tuples; concatenamos os chunks de audio.
    # Schema (Kokoro >=0.9): cada item eh (graphemes, phonemes, audio_tensor)
    # onde audio_tensor eh torch.Tensor float32 em 24kHz mono.
    audios = []
    for item in pipe(text, voice=voice):
        # extraimos o audio (campo 'audio' ou 3o elemento do tuple)
        a = getattr(item, "audio", None)
        if a is None and isinstance(item, (list, tuple)) and len(item) >= 3:
            a = item[2]
        if a is None:
            log.warning("synthesize: chunk sem audio, ignorando")
            continue
        # tensor -> numpy
        if hasattr(a, "detach"):
            a = a.detach().cpu().numpy()
        audios.append(np.asarray(a, dtype=np.float32).flatten())

    if not audios:
        raise RuntimeError("Kokoro retornou audio vazio")

    audio_24k = np.concatenate(audios)
    audio_8k = _resample(audio_24k, SOURCE_SR, TARGET_SR)
    audio_int16 = _to_pcm16(audio_8k)

    buf = io.BytesIO()
    sf.write(buf, audio_int16, TARGET_SR, format="WAV", subtype="PCM_16")
    data = buf.getvalue()

    elapsed = time.monotonic() - t0
    audio_seconds = len(audio_24k) / SOURCE_SR
    rtf = elapsed / audio_seconds if audio_seconds > 0 else 0.0
    log.info(
        "synthesize ok | chars=%d | wav_bytes=%d | audio_s=%.2f | elapsed=%.2fs | RTF=%.2f",
        len(text), len(data), audio_seconds, elapsed, rtf,
    )
    return data


# -----------------------------------------------------------------------------
# Self-test
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(name)s | %(message)s")

    text = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else (
        "Lembrete: consulta com doutor Matheus Dantas, na quinta-feira, dia 21 de maio, as 14 horas."
    )
    out_path = os.getenv("TTS_OUT", "/tmp/tts-test.wav")
    print(f"Sintetizando: {text!r}")
    wav = synthesize(text)
    with open(out_path, "wb") as f:
        f.write(wav)
    print(f"Salvo em {out_path} ({len(wav)} bytes)")
    print(f"Reproduza com: aplay {out_path}  (ou abra em qualquer player)")
