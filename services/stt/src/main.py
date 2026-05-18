"""
Servico HTTP STT (FastAPI).

Endpoints:
    GET  /healthz                  -> 200 ok
    POST /transcribe               -> {"text": "...", "language": "pt", ...}
        multipart/form-data com campo 'audio' (arquivo) ou body raw audio/wav

Rodar local:
    cd services/stt
    pip install -r requirements.txt
    uvicorn main:app --app-dir src --reload --port 8002

Em Docker:
    cd infra
    docker compose up -d stt

Teste:
    curl -X POST http://localhost:8002/transcribe \
      -F audio=@/tmp/teste.wav
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile

import engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("stt.api")

app = FastAPI(
    title="Lembrete STT",
    description="faster-whisper PT-BR -> texto transcrito.",
    version="0.1.0",
)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/transcribe")
async def transcribe(
    request: Request,
    audio: Optional[UploadFile] = File(default=None),
    language: Optional[str] = Form(default="pt"),
):
    """Aceita upload via multipart (campo 'audio') OU raw body de audio.

    Parametros opcionais (form):
      language: codigo ISO 639-1, default "pt". Use vazio pra auto-detect.
    """
    # Modo 1: multipart upload
    if audio is not None:
        audio_bytes = await audio.read()
    else:
        # Modo 2: raw body (curl --data-binary @arquivo.wav)
        audio_bytes = await request.body()

    if not audio_bytes:
        raise HTTPException(status_code=400, detail="audio nao recebido")

    lang = language if language and language.strip() else None  # None = auto

    try:
        result = engine.transcribe(audio_bytes, language=lang)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        log.exception("transcribe failed")
        raise HTTPException(status_code=500, detail=f"stt error: {e}")

    return result


@app.on_event("startup")
def _warmup():
    log.info("warming up whisper model...")
    try:
        engine._get_model()
        log.info("warmup done.")
    except Exception:
        log.exception("warmup failed (modelo pode estar baixando; continuando)")
