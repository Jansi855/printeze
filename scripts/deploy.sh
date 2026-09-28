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
        "$SOURCE_DIR/" "$APP_DIR/"
fi

cd "$APP_DIR"
"$VENV_DIR/bin/python" manage.py migrate --noinput
"$VENV_DIR/bin/python" manage.py collectstatic --noinput
"$VENV_DIR/bin/python" manage.py bootstrap_superuser

sudo systemctl restart "$SERVICE_NAME"
sudo systemctl is-active --quiet "$SERVICE_NAME"

for attempt in {1..20}; do
    if curl --fail --silent --show-error --max-time 5 "$HEALTH_URL" >/dev/null; then
        printf '%s\n' "$RELEASE_SHA" > "$APP_DIR/.deploy/current-release"
        echo "Deployment completed and health check passed."
        exit 0
    fi
    sleep 2
done

sudo systemctl status "$SERVICE_NAME" --no-pager -l || true
sudo journalctl -u "$SERVICE_NAME" -n 80 --no-pager || true
fail "health check did not pass: $HEALTH_URL"
