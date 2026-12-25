#!/usr/bin/env bash
# One-time server setup for Ubuntu 22.04 / 24.04 (Oracle Cloud Always Free,
# Google Cloud e2-micro, or any Linux VM). Safe to run again.
#
#   sudo git clone <your repo url> /opt/stocksage
#   cd /opt/stocksage && sudo bash deploy/setup-ubuntu.sh
#
# It installs Python, creates a "stocksage" system user, builds the virtualenv,
# creates .env from .env.example (first run only) and installs the systemd
# service. Later updates: sudo bash deploy/update.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_USER=stocksage

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo bash deploy/setup-ubuntu.sh" >&2
  exit 1
fi
if [[ "$APP_DIR" != /opt/* ]]; then
  echo "Put the app under /opt (e.g. /opt/stocksage). It is at $APP_DIR." >&2
  echo "The service runs as a locked-down user that cannot read home folders." >&2
  exit 1
fi

echo "==> Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 python3-venv python3-pip git tzdata

echo "==> Creating user '$APP_USER'"
if ! id -u "$APP_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
fi

echo "==> Building virtualenv (a few minutes on a small VM)"
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements.txt"

echo "==> Data folder and .env"
mkdir -p "$APP_DIR/data"
chown -R "$APP_USER:$APP_USER" "$APP_DIR/data"
NEW_ENV=0
if [[ ! -f "$APP_DIR/.env" ]]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  NEW_ENV=1
fi
# Readable by the service, not by other users.
chown "root:$APP_USER" "$APP_DIR/.env"
chmod 640 "$APP_DIR/.env"

echo "==> Installing systemd service"
sed "s#/opt/stocksage#$APP_DIR#g" "$APP_DIR/deploy/stocksage.service" > /etc/systemd/system/stocksage.service
systemctl daemon-reload
systemctl enable stocksage >/dev/null

if [[ $NEW_ENV -eq 1 ]]; then
  cat <<EOF

Almost done. Add your keys, then start it:
  sudo nano $APP_DIR/.env          # GROQ_API_KEY, GEMINI_API_KEY, TELEGRAM_*, DASHBOARD_PASSWORD
  sudo systemctl start stocksage
  journalctl -u stocksage -f       # watch it start (Ctrl+C to stop watching)
EOF
else
  systemctl restart stocksage
  sleep 3
  systemctl --no-pager --lines=5 status stocksage || true
  echo
  echo "Stock Sage is running. Check: curl -s http://127.0.0.1:8000/api/health"
fi
