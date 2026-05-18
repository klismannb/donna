#!/usr/bin/env bash
# Instala a Donna como servico systemd --user.
#
# O que faz:
#   1. Cria wrapper $HOME/.local/bin/lembrete-bot-runner.sh com paths
#      absolutos (resolve o problema de espacos no path do projeto).
#   2. Renderiza a unit injetando PROJECT_ROOT.
#   3. daemon-reload + enable + start.
#   4. Habilita linger pro user (rodar sem sessao ativa).

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PROJECT_BOT="$HERE"
PROJECT_ROOT="$(cd "$HERE/../.." && pwd)"
TEMPLATE="$HERE/lembrete-bot.service"

UNIT_DIR="$HOME/.config/systemd/user"
UNIT_FILE="$UNIT_DIR/lembrete-bot.service"

BIN_DIR="$HOME/.local/bin"
RUNNER="$BIN_DIR/lembrete-bot-runner.sh"

# --- sanity checks --------------------------------------------------------
if [ ! -f "$TEMPLATE" ]; then
  echo "ERRO: template nao encontrado: $TEMPLATE" >&2
  exit 1
fi
if [ ! -d "$PROJECT_BOT/.venv" ]; then
  echo "ERRO: venv nao encontrado em $PROJECT_BOT/.venv" >&2
  echo "      crie com: python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
  exit 1
fi
if [ ! -f "$PROJECT_ROOT/infra/.env" ]; then
  echo "ERRO: $PROJECT_ROOT/infra/.env nao existe" >&2
  exit 1
fi
if ! command -v systemctl &>/dev/null; then
  echo "ERRO: systemctl nao encontrado. WSL2 precisa de systemd habilitado:" >&2
  echo "      em /etc/wsl.conf:  [boot] systemd=true  e  wsl --shutdown" >&2
  exit 1
fi

# --- 1. Wrapper runner em path SEM espacos ($HOME/.local/bin) -------------
mkdir -p "$BIN_DIR"
echo "==> Criando wrapper em $RUNNER"
cat > "$RUNNER" <<EOF
#!/usr/bin/env bash
# Wrapper auto-gerado por install-systemd.sh.
# Razao: o path do projeto tem espacos ("Sistema de Lembrete") e o systemd
# nao lida bem com isso no ExecStart. Esse script vive em path sem espacos.
set -e
cd "$PROJECT_BOT"
export PYTHONPATH="$PROJECT_BOT/src"
exec "$PROJECT_BOT/.venv/bin/python" -m main
EOF
chmod +x "$RUNNER"

# --- 2. Renderiza unit (so substitui PROJECT_ROOT pra EnvironmentFile) ----
mkdir -p "$UNIT_DIR"
echo "==> Renderizando unit em $UNIT_FILE"
sed -e "s|__PROJECT_ROOT__|$PROJECT_ROOT|g" \
    "$TEMPLATE" > "$UNIT_FILE"
chmod 644 "$UNIT_FILE"

# --- 3. Linger (rodar sem sessao ativa) -----------------------------------
echo "==> Habilitando linger pro user (precisa sudo uma vez)..."
sudo loginctl enable-linger "$USER" || echo "(ja habilitado, ok)"

# --- 4. Reload + enable + start -------------------------------------------
echo "==> systemctl --user daemon-reload"
systemctl --user daemon-reload

echo "==> systemctl --user enable --now lembrete-bot"
systemctl --user enable --now lembrete-bot

sleep 2
echo ""
echo "==> Status:"
systemctl --user --no-pager status lembrete-bot | head -25 || true

echo ""
echo "Pronto."
echo ""
echo "Comandos uteis:"
echo "  systemctl --user status lembrete-bot"
echo "  systemctl --user restart lembrete-bot"
echo "  journalctl --user -u lembrete-bot -f"
