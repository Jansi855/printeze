#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="${1:?application directory required}"
VENV_DIR="$APP_DIR/.venv"
APP_USER="${SUDO_USER:-$(id -un)}"
SYSTEMD_DIR="${ANALYTICS_SYSTEMD_DIR:-/etc/systemd/system}"
SERVICE_TEMP="$(mktemp)"
trap 'rm -f "$SERVICE_TEMP"' EXIT
sed -e "s|@APP_USER@|$APP_USER|g" -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@VENV_DIR@|$VENV_DIR|g" \
    "$APP_DIR/deploy/systemd/printezy-analytics.service" > "$SERVICE_TEMP"
sudo install -m 0644 "$SERVICE_TEMP" "$SYSTEMD_DIR/printezy-analytics.service"
sudo install -m 0644 "$APP_DIR/deploy/systemd/printezy-analytics.timer" "$SYSTEMD_DIR/printezy-analytics.timer"
sudo systemctl daemon-reload
sudo systemctl enable --now printezy-analytics.timer
sudo systemctl is-active --quiet printezy-analytics.timer
"$VENV_DIR/bin/python" "$APP_DIR/manage.py" maintain_analytics
