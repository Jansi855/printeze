#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="${APP_DIR:-/home/ec2-user/printez}"
SERVICE_NAME="${SERVICE_NAME:-printezy.service}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000/health/}"
SOURCE_DIR="${1:-$APP_DIR}"
VENV_DIR="$APP_DIR/.venv"
LOCK_FILE="${DEPLOY_LOCK_FILE:-/tmp/printezy-deploy.lock}"
RELEASE_SHA="${RELEASE_SHA:-manual}"
NGINX_CONFIG_SOURCE="$SOURCE_DIR/deploy/nginx/printezy.conf"
NGINX_CONFIG_TARGET="${NGINX_CONFIG_TARGET:-/etc/nginx/conf.d/printezy.conf}"
CLEANUP_SERVICE_SOURCE="$SOURCE_DIR/deploy/systemd/printezy-cleanup.service"
CLEANUP_TIMER_SOURCE="$SOURCE_DIR/deploy/systemd/printezy-cleanup.timer"
PROCESSING_CONFIG_SOURCE="$SOURCE_DIR/deploy/systemd/printezy-processing.conf"

fail() {
    echo "Deployment failed: $*" >&2
    exit 1
}

[[ -d "$APP_DIR" ]] || fail "application directory does not exist: $APP_DIR"
[[ -f "$APP_DIR/.env" ]] || fail "production environment file is missing: $APP_DIR/.env"
[[ -x "$VENV_DIR/bin/python" ]] || fail "virtual environment is missing: $VENV_DIR"
[[ -f "$SOURCE_DIR/manage.py" ]] || fail "release does not contain manage.py: $SOURCE_DIR"
[[ -f "$SOURCE_DIR/requirements.txt" ]] || fail "release does not contain requirements.txt: $SOURCE_DIR"
[[ -f "$NGINX_CONFIG_SOURCE" ]] || fail "release does not contain the Nginx configuration: $NGINX_CONFIG_SOURCE"
[[ -f "$CLEANUP_SERVICE_SOURCE" ]] || fail "release does not contain the cleanup systemd service: $CLEANUP_SERVICE_SOURCE"
[[ -f "$CLEANUP_TIMER_SOURCE" ]] || fail "release does not contain the cleanup systemd timer: $CLEANUP_TIMER_SOURCE"
[[ -f "$PROCESSING_CONFIG_SOURCE" ]] || fail "release does not contain the processing configuration: $PROCESSING_CONFIG_SOURCE"

exec 9>"$LOCK_FILE"
flock -n 9 || fail "another deployment is already running"

# A staged release loads the production configuration for Django's preflight
# checks without copying or exposing the environment file.
if [[ "$SOURCE_DIR" != "$APP_DIR" ]]; then
    ln -sfn "$APP_DIR/.env" "$SOURCE_DIR/.env"
fi

"$VENV_DIR/bin/pip" install --disable-pip-version-check -r "$SOURCE_DIR/requirements.txt"

"$VENV_DIR/bin/python" - "$SOURCE_DIR/.env" <<'PY' || fail "LibreOffice is required for DOC, DOCX, PPT, and PPTX conversion"
import os
import shutil
import sys
from dotenv import load_dotenv

load_dotenv(sys.argv[1])
binary = os.getenv("SOFFICE_BINARY") or shutil.which("soffice") or shutil.which("libreoffice")
if not binary or not os.access(binary, os.X_OK):
    sys.exit(1)
PY

(
    cd "$SOURCE_DIR"
    "$VENV_DIR/bin/python" manage.py check --deploy
    "$VENV_DIR/bin/python" manage.py makemigrations --check --dry-run
)

if ! sudo cmp -s "$NGINX_CONFIG_SOURCE" "$NGINX_CONFIG_TARGET"; then
    sudo install -m 0644 "$NGINX_CONFIG_SOURCE" "$NGINX_CONFIG_TARGET"
    sudo nginx -t
    sudo nginx -s reload
else
    sudo nginx -t
fi

if [[ "$SOURCE_DIR" != "$APP_DIR" ]]; then
    rsync -a --delete-delay \
        --exclude='.deploy/' \
        --exclude='.env' \
        --exclude='.venv/' \
        --exclude='.git/' \
        --exclude='.geocoding-cache/' \
        --exclude='media/' \
        --exclude='staticfiles/' \
        --exclude='tmp/' \
        "$SOURCE_DIR/" "$APP_DIR/"
fi

cd "$APP_DIR"
"$VENV_DIR/bin/python" manage.py migrate --noinput
"$VENV_DIR/bin/python" manage.py collectstatic --noinput
"$VENV_DIR/bin/python" manage.py bootstrap_superuser

# Keep expired-job cleanup on the application host, using the same code,
# environment, and virtualenv as the web service.
CLEANUP_SERVICE_TEMP="$(mktemp)"
CLEANUP_TIMER_TEMP="$(mktemp)"
PROCESSING_CONFIG_TEMP="$(mktemp)"
trap 'rm -f "$CLEANUP_SERVICE_TEMP" "$CLEANUP_TIMER_TEMP" "$PROCESSING_CONFIG_TEMP"' EXIT
APP_USER="${SUDO_USER:-$(id -un)}"
sed \
    -e "s|@APP_USER@|$APP_USER|g" \
    -e "s|@APP_DIR@|$APP_DIR|g" \
    -e "s|@VENV_DIR@|$VENV_DIR|g" \
    "$APP_DIR/deploy/systemd/printezy-cleanup.service" > "$CLEANUP_SERVICE_TEMP"
cp "$APP_DIR/deploy/systemd/printezy-cleanup.timer" "$CLEANUP_TIMER_TEMP"
sed \
    -e "s|@APP_DIR@|$APP_DIR|g" \
    -e "s|@VENV_DIR@|$VENV_DIR|g" \
    "$APP_DIR/deploy/systemd/printezy-processing.conf" > "$PROCESSING_CONFIG_TEMP"
install -d -m 0700 "$APP_DIR/tmp/processing"
sudo install -d -m 0755 "/etc/systemd/system/$SERVICE_NAME.d"

SYSTEMD_UNITS_CHANGED=false
for unit in printezy-cleanup.service printezy-cleanup.timer; do
    if [[ "$unit" == "printezy-cleanup.service" ]]; then
        candidate="$CLEANUP_SERVICE_TEMP"
    else
        candidate="$CLEANUP_TIMER_TEMP"
    fi
    if ! sudo cmp -s "$candidate" "/etc/systemd/system/$unit" 2>/dev/null; then
        sudo install -m 0644 "$candidate" "/etc/systemd/system/$unit"
        SYSTEMD_UNITS_CHANGED=true
    fi
done
if ! sudo cmp -s "$PROCESSING_CONFIG_TEMP" "/etc/systemd/system/$SERVICE_NAME.d/zz-processing.conf" 2>/dev/null; then
    sudo install -m 0644 "$PROCESSING_CONFIG_TEMP" "/etc/systemd/system/$SERVICE_NAME.d/zz-processing.conf"
    SYSTEMD_UNITS_CHANGED=true
fi
if [[ "$SYSTEMD_UNITS_CHANGED" == true ]]; then
    sudo systemctl daemon-reload
fi

bash "$APP_DIR/scripts/setup_analytics.sh" "$APP_DIR"
bash "$APP_DIR/scripts/setup_logging.sh" "$APP_DIR"
sudo systemctl restart "$SERVICE_NAME"
sudo systemctl is-active --quiet "$SERVICE_NAME"

for attempt in {1..20}; do
    if curl --fail --silent --show-error --max-time 5 --header 'X-Forwarded-Proto: https' "$HEALTH_URL" \
        | "$VENV_DIR/bin/python" -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("status") == "ok" else 1)'; then
        sudo systemctl enable printezy-cleanup.timer
        sudo systemctl restart printezy-cleanup.timer
        sudo systemctl is-active --quiet printezy-cleanup.timer || fail "cleanup timer is not active"
        printf '%s\n' "$RELEASE_SHA" > "$APP_DIR/.deploy/current-release"
        echo "Deployment completed and health check passed."
        exit 0
    fi
    sleep 2
done

sudo systemctl status "$SERVICE_NAME" --no-pager -l || true
sudo journalctl -u "$SERVICE_NAME" -n 80 --no-pager || true
fail "health check did not pass: $HEALTH_URL"
