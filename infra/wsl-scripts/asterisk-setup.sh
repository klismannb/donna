#!/usr/bin/env bash
# =============================================================================
# asterisk-setup.sh
# Instala Asterisk no Ubuntu (dentro do WSL2) e copia os configs do projeto.
#
# Como rodar (dentro do WSL2, na pasta do projeto):
#   bash infra/wsl-scripts/asterisk-setup.sh
#
# Pre-requisitos:
#   - Ubuntu 22.04 ou 24.04 no WSL2.
#   - Sudo configurado.
#   - Repositorio do projeto clonado em $HOME (ou em /mnt/c/... funciona, mas
#     considere copiar pra dentro do filesystem do WSL pra performance).
# =============================================================================
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG_SRC="${PROJECT_DIR}/infra/asterisk-config"
CONFIG_DST="/etc/asterisk"
SOUNDS_DIR="/var/lib/asterisk/sounds/lembrete"
SPOOL_DIR="/var/spool/asterisk/lembrete-respostas"

echo "==> Atualizando apt..."
sudo apt update

echo "==> Instalando Asterisk..."
# Nota: nao existe pacote 'asterisk-core-sounds-pt-br' nos repos oficiais Ubuntu.
# Os sons PT-BR dos lembretes vem do nosso TTS (Fase 1). Os prompts auxiliares
# (beep, demo-thanks, auth-thankyou) vem do asterisk-core-sounds-en, instalado
# automaticamente como dependencia do pacote asterisk.
sudo DEBIAN_FRONTEND=noninteractive apt install -y asterisk

echo "==> Versao instalada:"
asterisk -V

echo "==> Backup dos configs originais (apenas na primeira execucao)..."
for f in manager.conf pjsip.conf extensions.conf; do
  if [ ! -f "${CONFIG_DST}/${f}.orig" ]; then
    sudo cp "${CONFIG_DST}/${f}" "${CONFIG_DST}/${f}.orig"
    echo "    Backup: ${CONFIG_DST}/${f}.orig"
  else
    echo "    Backup ja existe: ${CONFIG_DST}/${f}.orig"
  fi
done

echo "==> ATENCAO: Os arquivos *.sample do projeto contem PLACEHOLDERS."
echo "    Edite primeiro:"
echo "      - infra/asterisk-config/manager.conf.sample  (AMI_SECRET_PLACEHOLDER)"
echo "      - infra/asterisk-config/pjsip.conf.sample    (SECRETARIA_SECRET_PLACEHOLDER)"
echo ""
read -p "Ja editou os placeholders? Continuar com a copia? [y/N] " ans
if [[ ! "$ans" =~ ^[Yy]$ ]]; then
  echo "Abortado. Edite os arquivos e rode de novo."
  exit 1
fi

echo "==> Copiando configs do projeto..."
sudo cp "${CONFIG_SRC}/manager.conf.sample"    "${CONFIG_DST}/manager.conf"
sudo cp "${CONFIG_SRC}/pjsip.conf.sample"      "${CONFIG_DST}/pjsip.conf"
sudo cp "${CONFIG_SRC}/extensions.conf.sample" "${CONFIG_DST}/extensions.conf"
sudo chown root:asterisk "${CONFIG_DST}"/{manager,pjsip,extensions}.conf
sudo chmod 640           "${CONFIG_DST}"/{manager,pjsip,extensions}.conf

echo "==> Criando diretorios de audio do projeto..."
sudo mkdir -p "${SOUNDS_DIR}" "${SPOOL_DIR}"
sudo chown -R asterisk:asterisk "${SOUNDS_DIR}" "${SPOOL_DIR}"
sudo chmod 755 "${SOUNDS_DIR}" "${SPOOL_DIR}"

echo "==> Habilitando Asterisk no boot (systemd)..."
if command -v systemctl &>/dev/null && systemctl --version &>/dev/null; then
  sudo systemctl enable asterisk || true
  sudo systemctl restart asterisk || sudo service asterisk restart
else
  # WSL2 sem systemd: precisamos rodar manualmente.
  echo "    AVISO: systemd nao detectado. Subindo via 'service'."
  sudo service asterisk restart
fi

sleep 2

echo "==> Status:"
sudo asterisk -rx 'core show version' || true
sudo asterisk -rx 'pjsip show endpoints' || true
sudo asterisk -rx 'manager show users' || true

echo ""
echo "OK. Pra entrar no console do Asterisk:  sudo asterisk -rvvv"
echo "Pra recarregar configs depois de editar:"
echo "    sudo asterisk -rx 'manager reload'"
echo "    sudo asterisk -rx 'pjsip reload'"
echo "    sudo asterisk -rx 'dialplan reload'"
