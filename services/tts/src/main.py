"""
Servico HTTP TTS (FastAPI).

Endpoints:
    GET  /healthz             -> 200 ok
    POST /synthesize          -> WAV 8kHz 16-bit mono (audio/wav)
        body JSON: {"text": "...", "voice": "pf_dora" | "pm_alex" | ...}
    GET  /voices              -> lista vozes PT-BR conhecidas

Rodar local:
    cd services/tts
    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    uvicorn src.main:app --reload --port 8001

Em Docker:
    cd infra
    docker compose up -d tts
"""
from __future__ import annotations

import logging
from io import BytesIO
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

import engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("tts.api")

app = FastAPI(
    title="Lembrete TTS",
    description="Kokoro PT-BR -> WAV 8kHz 16-bit mono (Asterisk-friendly).",
    version="0.1.0",
)


class SynthesizeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    voice: Optional[str] = Field(default=None, description="Voz Kokoro PT-BR (pf_dora, pm_alex, ...)")


# Vozes PT-BR conhecidas (lista pode mudar entre releases do modelo)
KNOWN_VOICES_PT = [
    {"id": "pf_dora", "gender": "female", "default": True},
    {"id": "pm_alex", "gender": "male", "default": False},
]


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/voices")
def voices():
    return {"voices": KNOWN_VOICES_PT, "default": engine.DEFAULT_VOICE}


@app.post("/synthesize")
def synthesize(req: SynthesizeRequest):
    try:
        wav = engine.synthesize(req.text, voice=req.voice)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        log.exception("synthesize failed")
        raise HTTPException(status_code=500, detail=f"tts error: {e}")
    return Response(
        content=wav,
        media_type="audio/wav",
        headers={"Content-Disposition": 'inline; filename="reminder.wav"'},
    )


# Aquece o modelo no startup pra primeira requisicao nao demorar
@app.on_event("startup")
def _warmup():
    log.info("warming up kokoro pipeline...")
    try:
        engine._get_pipeline()
        log.info("warmup done.")
    except Exception:
        log.exception("warmup failed (modelo pode estar baixando; continuando)")
