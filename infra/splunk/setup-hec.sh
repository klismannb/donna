#!/usr/bin/env bash
# =============================================================================
# setup-hec.sh
# Configura o Splunk para receber logs via HTTP Event Collector (HEC).
#
# O que faz:
#   1. Verifica que o Splunk esta de pe.
#   2. Cria o index 'lembrete'.
#   3. Habilita o HEC global.
#   4. Cria (ou recria) o token HEC com o valor de SPLUNK_HEC_TOKEN do .env.
#      Se SPLUNK_HEC_TOKEN estiver vazio, gera um UUID novo e imprime.
#
# Como rodar:
#   cd infra
#   docker compose up -d splunk          # primeira vez: aguarde ~90s
#   bash splunk/setup-hec.sh
#
# Dependencias: curl, uuidgen (ou /proc/sys/kernel/random/uuid).
# =============================================================================
set -euo pipefail

# carrega .env
ENV_FILE="$(cd "$(dirname "$0")/.." && pwd)/.env"
if [ ! -f "$ENV_FILE" ]; then
  echo "ERRO: nao achei $ENV_FILE. Copie .env.example -> .env primeiro."
  exit 1
fi
set -a; . "$ENV_FILE"; set +a

SPLUNK_MGMT="https://localhost:8089"
SPLUNK_USER="admin"
SPLUNK_PASS="${SPLUNK_PASSWORD:?Faltando SPLUNK_PASSWORD no .env}"
INDEX="${SPLUNK_INDEX:-lembrete}"

# Gera token se nao tiver
if [ -z "${SPLUNK_HEC_TOKEN:-}" ]; then
  if command -v uuidgen &>/dev/null; then
    SPLUNK_HEC_TOKEN="$(uuidgen | tr 'A-Z' 'a-z')"
  else
    SPLUNK_HEC_TOKEN="$(cat /proc/sys/kernel/random/uuid)"
  fi
  echo ">>> Gerei um token HEC novo: $SPLUNK_HEC_TOKEN"
  echo ">>> ADICIONE NO .env:  SPLUNK_HEC_TOKEN=$SPLUNK_HEC_TOKEN"
fi

curl_splunk() {
  curl -sSk -u "${SPLUNK_USER}:${SPLUNK_PASS}" "$@"
}

echo "==> Aguardando Splunk ficar pronto..."
for i in {1..30}; do
  if curl_splunk "${SPLUNK_MGMT}/services/server/info" -o /dev/null -w '%{http_code}' | grep -q '^200$'; then
    echo "    OK"
    break
  fi
  sleep 5
  if [ "$i" -eq 30 ]; then
    echo "ERRO: Splunk nao respondeu em 150s. Cheque 'docker logs lembrete-splunk'."
    exit 1
  fi
done

echo "==> Criando index '${INDEX}' (idempotente)..."
curl_splunk -X POST "${SPLUNK_MGMT}/services/data/indexes" \
  -d "name=${INDEX}" \
  -d "datatype=event" \
  -o /dev/null -w 'HTTP %{http_code}\n' || true

echo "==> Habilitando HEC global..."
curl_splunk -X POST "${SPLUNK_MGMT}/servicesNS/nobody/splunk_httpinput/data/inputs/http/http" \
  -d 'disabled=0' \
  -d 'enableSSL=0' \
  -d 'port=8088' \
  -o /dev/null -w 'HTTP %{http_code}\n'

echo "==> Removendo token anterior chamado 'lembrete-bot' (se existir)..."
curl_splunk -X DELETE "${SPLUNK_MGMT}/servicesNS/nobody/splunk_httpinput/data/inputs/http/lembrete-bot" \
  -o /dev/null -w 'HTTP %{http_code}\n' || true

echo "==> Criando token HEC 'lembrete-bot'..."
RESP="$(curl_splunk -X POST "${SPLUNK_MGMT}/servicesNS/nobody/splunk_httpinput/data/inputs/http" \
  -d "name=lembrete-bot" \
  -d "token=${SPLUNK_HEC_TOKEN}" \
  -d "index=${INDEX}" \
  -d "indexes=${INDEX}" \
  -d "sourcetype=_json" \
  -d "disabled=0")"
echo "$RESP" | head -c 400; echo

echo ""
echo "OK. Teste com (note: 'event' precisa ser objeto JSON, nao string,"
echo "porque o sourcetype eh _json):"
echo "  curl -sk http://localhost:8088/services/collector \\"
echo "    -H 'Authorization: Splunk ${SPLUNK_HEC_TOKEN}' \\"
echo "    -d '{\"event\":{\"msg\":\"ping\",\"level\":\"INFO\"},\"sourcetype\":\"_json\",\"index\":\"${INDEX}\"}'"
echo ""
echo "Depois busque no Splunk Web (http://localhost:8000):  index=${INDEX}"
