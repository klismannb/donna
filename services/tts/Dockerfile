# TTS service — Kokoro PT-BR + FastAPI
#
# Imagem fica grande (~5GB) por causa do PyTorch que vem como dep do kokoro.
# Em troca: voz feminina/masculina PT-BR nativas, qualidade alta, sem GPU.
#
# Build:
#   cd services/tts
#   docker build -t lembrete-tts .
#
# Run standalone:
#   docker run --rm -p 8001:8001 lembrete-tts
#
# Modo via docker compose: configurado no infra/docker-compose.yml.

FROM python:3.11-slim

# Dependencias do sistema:
# - espeak-ng: fallback de fonemizacao usado pelo misaki/Kokoro
# - libsndfile1: necessario pelo soundfile
# - curl: pra healthcheck
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        espeak-ng \
        libsndfile1 \
        curl \
        ca-certificates && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pre-baixa o modelo Kokoro pra primeira execucao nao demorar (~310 MB).
# Comentado por default — desconmente se quiser modelo embutido na imagem.
# RUN python -c "from kokoro import KPipeline; KPipeline(lang_code='p')"

COPY src/ ./src/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8001 \
    HOST=0.0.0.0

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -fs http://localhost:8001/healthz || exit 1

# Usamos --app-dir src pra que main.py possa fazer `import engine` (top-level).
CMD ["uvicorn", "main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
