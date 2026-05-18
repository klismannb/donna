# STT service — faster-whisper PT-BR + FastAPI
#
# Imagem mais leve que TTS (faster-whisper usa CTranslate2, sem PyTorch).
# Modelo 'small' (multilingue, ~500MB) baixado no primeiro startup.
#
# Build:
#   cd services/stt
#   docker build -t lembrete-stt .

FROM python:3.11-slim

# Dependencias de sistema:
# - ffmpeg: pra decodificar varios formatos de audio
# - libsndfile1: complemento pra audio I/O
# - curl: pra healthcheck
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ffmpeg \
        libsndfile1 \
        curl \
        ca-certificates && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8002 \
    HOST=0.0.0.0 \
    WHISPER_MODEL=small \
    WHISPER_DEVICE=cpu \
    WHISPER_COMPUTE_TYPE=int8

EXPOSE 8002

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -fs http://localhost:8002/healthz || exit 1

# --app-dir src pra import top-level dos modulos
CMD ["uvicorn", "main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8002", "--workers", "1"]
