#!/usr/bin/env bash
# Aplica savedsearches.conf no container Splunk.
#
# Pre-requisito: container `lembrete-splunk` rodando e .env tem SPLUNK_PASSWORD.
#
# Uso:
#   cd infra
#   bash splunk/apply-saved-searches.sh

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="$(cd "$HERE/.." && pwd)/.env"
SRC="$HERE/apps/lembrete/savedsearches.conf"
DST="/opt/splunk/etc/apps/search/local/savedsearches.conf"

if [ ! -f "$ENV_FILE" ]; then
  echo "ERRO: $ENV_FILE nao encontrado"
  exit 1
fi
set -a; . "$ENV_FILE"; set +a

if [ ! -f "$SRC" ]; then
  echo "ERRO: $SRC nao encontrado"
  exit 1
fi

CONTAINER="${SPLUNK_CONTAINER:-lembrete-splunk}"

echo "==> Copiando savedsearches.conf pra dentro do container..."
# Container Splunk roda como user 'splunk', nao root. Usamos --user 0 (root)
# pra todas as ops de filesystem privilegiadas (mkdir, chown).
docker exec --user 0 "$CONTAINER" mkdir -p /opt/splunk/etc/apps/search/local/
docker cp "$SRC" "$CONTAINER:$DST"
docker exec --user 0 "$CONTAINER" chown splunk:splunk "$DST"
docker exec --user 0 "$CONTAINER" chmod 644 "$DST"

echo "==> Recarregando configs do Splunk..."
docker exec "$CONTAINER" /opt/splunk/bin/splunk reload search-config \
  -auth "admin:${SPLUNK_PASSWORD}" || true

echo "==> Listando saved searches do app search:"
docker exec "$CONTAINER" /opt/splunk/bin/splunk list saved-search \
  -auth "admin:${SPLUNK_PASSWORD}" 2>/dev/null \
  | grep -E "^\s*name\s*=\s*lembrete" || \
  echo "(sem reports 'lembrete - *' visiveis; recarregue Splunk Web e cheque em Reports)"

echo ""
echo "OK. Acesse Splunk Web -> Search & Reporting -> Reports."
echo "Vai ver 8 reports nomeados 'lembrete - ...'"
