#!/usr/bin/env bash
# Backup criptografado do SQLite da Donna (M-02 do security audit).
#
# Faz:
#   1. Snapshot consistente do DB (sqlite3 .backup).
#   2. Comprime com gzip.
#   3. Criptografa simetricamente com gpg AES256.
#   4. Salva em ~/lembrete-data/backups/lembrete-<DATE>.db.gz.gpg
#
# Pra restaurar:
#   gpg --decrypt arquivo.db.gz.gpg | gunzip > restored.db
#
# Pra automatizar diariamente, ver Fase 3 do DESIGN (cron/systemd timer).

set -euo pipefail

# Carrega .env (precisa de LEMBRETE_BACKUP_PASSPHRASE setado)
ENV_FILE="${LEMBRETE_ENV_FILE:-$(cd "$(dirname "$0")/../.." && pwd)/infra/.env}"
if [ -f "$ENV_FILE" ]; then
  set -a; . "$ENV_FILE"; set +a
fi

DB="${LEMBRETE_DB_PATH:-$HOME/lembrete-data/lembrete.db}"
BACKUP_DIR="${LEMBRETE_BACKUP_DIR:-$HOME/lembrete-data/backups}"
PASSPHRASE="${LEMBRETE_BACKUP_PASSPHRASE:-}"

if [ ! -f "$DB" ]; then
  echo "ERRO: DB nao encontrado em $DB" >&2
  exit 1
fi
if [ -z "$PASSPHRASE" ]; then
  echo "ERRO: LEMBRETE_BACKUP_PASSPHRASE nao setado." >&2
  echo "      defina no infra/.env. Use senha forte e guarde em password manager." >&2
  exit 1
fi
if ! command -v gpg &>/dev/null; then
  echo "ERRO: gpg nao encontrado (apt install gnupg)" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"
DATE="$(date '+%Y%m%d-%H%M%S')"
OUT_GZ="$BACKUP_DIR/lembrete-${DATE}.db.gz"
OUT_GPG="${OUT_GZ}.gpg"

# 1. Snapshot SQLite consistente (lock-free)
TMP_DB="$(mktemp)"
trap "rm -f '$TMP_DB' '$OUT_GZ'" EXIT
sqlite3 "$DB" ".backup '$TMP_DB'"

# 2. gzip
gzip -c "$TMP_DB" > "$OUT_GZ"

# 3. gpg AES256 (passphrase via stdin pra nao vazar em argv)
echo -n "$PASSPHRASE" | gpg --batch --quiet --yes \
  --symmetric --cipher-algo AES256 \
  --passphrase-fd 0 \
  -o "$OUT_GPG" "$OUT_GZ"

# Permissoes restritivas
chmod 600 "$OUT_GPG"

# Limpa intermediarios
rm -f "$TMP_DB" "$OUT_GZ"
trap - EXIT

SIZE=$(du -h "$OUT_GPG" | cut -f1)
echo "OK: $OUT_GPG ($SIZE)"
echo ""
echo "Pra restaurar:"
echo "  gpg --decrypt '$OUT_GPG' | gunzip > restored.db"
