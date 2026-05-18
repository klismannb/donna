"""
Configuracao do bot. Carrega .env e expoe constantes tipadas.

Uso:
    import config
    print(config.TZ, config.DB_PATH)

Layout (flat sem pacote nomeado):
    services/bot/
        src/                <-- PYTHONPATH aponta aqui
            config.py
            db.py
            ...
        .env                <-- variaveis carregadas daqui (ou de infra/.env)

A ordem de busca do .env eh:
  1. $LEMBRETE_ENV_FILE se setado
  2. <project_root>/infra/.env  (caminho do design)
  3. <project_root>/.env
"""
from __future__ import annotations

import os
from pathlib import Path
from zoneinfo import ZoneInfo

# --- Localizacao do projeto --------------------------------------------------
# src/config.py -> src -> bot -> services -> <PROJECT_ROOT>
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def _find_env_file() -> Path | None:
    override = os.getenv("LEMBRETE_ENV_FILE")
    if override:
        p = Path(override)
        if p.is_file():
            return p
    for candidate in (PROJECT_ROOT / "infra" / ".env", PROJECT_ROOT / ".env"):
        if candidate.is_file():
            return candidate
    return None


def _load_env_file(path: Path) -> None:
    """Loader minimo de .env: KEY=VALUE por linha, ignora comentarios e vazios.

    Nao executa shell, nao expande variaveis. Se voce precisar de aspas no
    valor (caracteres como $ ou espacos), envolva com aspas simples ou duplas.
    """
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        # nao sobrescreve variaveis ja setadas no ambiente
        os.environ.setdefault(key, value)


_env_path = _find_env_file()
if _env_path:
    _load_env_file(_env_path)


def _getenv_required(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise RuntimeError(f"Variavel de ambiente {key} nao definida (cheque .env)")
    return val


def _getenv_int(key: str, default: int) -> int:
    return int(os.getenv(key, str(default)))


def _flag(value: str | None) -> str:
    return "(set)" if value else "(missing)"


# --- Paths -------------------------------------------------------------------
# Por padrao, dados ficam em ~/lembrete-data/  (Decisao 25: bot nativo, nao Docker)
DATA_DIR = Path(os.getenv("LEMBRETE_DATA_DIR", str(Path.home() / "lembrete-data")))
DB_PATH = Path(os.getenv("LEMBRETE_DB_PATH", str(DATA_DIR / "lembrete.db")))
LOG_DIR = Path(os.getenv("LEMBRETE_LOG_DIR", str(DATA_DIR / "logs")))
BACKUP_DIR = Path(os.getenv("LEMBRETE_BACKUP_DIR", str(DATA_DIR / "backups")))

# Pastas que Asterisk le/escreve (precisam ser acessiveis pelo bot)
AUDIO_DIR = Path(
    os.getenv("LEMBRETE_AUDIO_DIR", "/var/lib/asterisk/sounds/lembrete")
)
RESPOSTAS_DIR = Path(
    os.getenv("LEMBRETE_RESPOSTAS_DIR", "/var/spool/asterisk/lembrete-respostas")
)

# --- Timezone ----------------------------------------------------------------
TZ_NAME = os.getenv("TZ", "America/Recife")
TZ = ZoneInfo(TZ_NAME)

# --- Telegram ----------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# --- Asterisk AMI ------------------------------------------------------------
AMI_HOST = os.getenv("ASTERISK_HOST", "127.0.0.1")
AMI_PORT = _getenv_int("ASTERISK_AMI_PORT", 5038)
AMI_USER = os.getenv("ASTERISK_AMI_USER", "lembrete-bot")
AMI_SECRET = os.getenv("ASTERISK_AMI_SECRET", "")
AMI_RAMAL_DESTINO = os.getenv("ASTERISK_RAMAL_DESTINO", "PJSIP/secretaria")

# --- Splunk HEC --------------------------------------------------------------
SPLUNK_HEC_URL = os.getenv(
    "SPLUNK_HEC_URL", "http://localhost:8088/services/collector"
)
SPLUNK_HEC_TOKEN = os.getenv("SPLUNK_HEC_TOKEN", "")
SPLUNK_INDEX = os.getenv("SPLUNK_INDEX", "lembrete")

# --- LLM (Ollama) ------------------------------------------------------------
# Decisao 25 (revisada final): Ollama local. Zero custo, zero rede externa.
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

# --- TTS / STT (servicos HTTP locais) ----------------------------------------
TTS_URL = os.getenv("TTS_URL", "http://localhost:8001")
STT_URL = os.getenv("STT_URL", "http://localhost:8002")

# --- Disparo -----------------------------------------------------------------
MAX_TENTATIVAS_LIGACAO = _getenv_int("MAX_TENTATIVAS_LIGACAO", 3)
INTERVALO_REDIAL_SEG = _getenv_int("INTERVALO_REDIAL_SEG", 5 * 60)  # 5 min

# --- Logging -----------------------------------------------------------------
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()


def ensure_dirs() -> None:
    """Cria diretorios de dados se ainda nao existirem.

    Nao tenta criar /var/lib/asterisk/sounds/lembrete (precisa de sudo).
    Esse diretorio eh criado pelo asterisk-setup.sh.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    # Diagnostico: rode `python config.py` pra ver o estado
    print(f"PROJECT_ROOT       = {PROJECT_ROOT}")
    print(f".env carregado de  = {_env_path}")
    print(f"TZ                 = {TZ_NAME}")
    print(f"DATA_DIR           = {DATA_DIR}")
    print(f"DB_PATH            = {DB_PATH}")
    print(f"AUDIO_DIR          = {AUDIO_DIR}")
    print(f"TELEGRAM_BOT_TOKEN = {_flag(TELEGRAM_BOT_TOKEN)}")
    print(f"TELEGRAM_CHAT_ID   = {_flag(TELEGRAM_CHAT_ID)}")
    print(f"AMI_HOST           = {AMI_HOST}:{AMI_PORT}")
    print(f"AMI_SECRET         = {_flag(AMI_SECRET)}")
    print(f"SPLUNK_HEC_URL     = {SPLUNK_HEC_URL}")
    print(f"SPLUNK_HEC_TOKEN   = {_flag(SPLUNK_HEC_TOKEN)}")
    print(f"OLLAMA_URL         = {OLLAMA_URL}")
    print(f"OLLAMA_MODEL       = {OLLAMA_MODEL}")
