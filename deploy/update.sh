#!/usr/bin/env bash
# Pull the latest code, update packages and restart.  sudo bash deploy/update.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }

cd "$APP_DIR"
git pull --ff-only
"$APP_DIR/venv/bin/pip" install -q -r requirements.txt
# Pick up changes to the unit file too.
sed "s#/opt/stocksage#$APP_DIR#g" deploy/stocksage.service > /etc/systemd/system/stocksage.service
systemctl daemon-reload
systemctl restart stocksage
sleep 3
systemctl --no-pager --lines=5 status stocksage || true
