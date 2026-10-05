#!/usr/bin/env bash
set -Eeuo pipefail
SOURCE_DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
SERVICE_NAME="${SERVICE_NAME:-printezy.service}"

sudo install -d -m 0755 "/etc/systemd/system/$SERVICE_NAME.d" /etc/systemd/journald.conf.d
sudo install -m 0644 "$SOURCE_DIR/deploy/systemd/printezy-journal.conf" "/etc/systemd/system/$SERVICE_NAME.d/logging.conf"
sudo install -m 0644 "$SOURCE_DIR/deploy/systemd/journald-printeze.conf" /etc/systemd/journald.conf.d/printeze.conf
sudo systemctl daemon-reload
sudo systemctl restart systemd-journald.service
sudo journalctl --flush

if ! command -v alloy >/dev/null; then
    echo "JSON logs are retained locally. Install/configure Grafana Alloy to forward to Grafana Cloud."
    exit 0
fi

sudo python3 "$SOURCE_DIR/scripts/configure_alloy_logging.py" "$SOURCE_DIR/deploy/grafana/printeze.alloy"
sudo usermod -aG adm,systemd-journal alloy
sudo install -d -m 0755 /etc/systemd/system/alloy.service.d
sudo install -m 0644 "$SOURCE_DIR/deploy/systemd/alloy-resources.conf" /etc/systemd/system/alloy.service.d/resources.conf
# The package installer may put the ingestion token in this drop-in.
if sudo test -f /etc/systemd/system/alloy.service.d/env.conf; then
    sudo chmod 0600 /etc/systemd/system/alloy.service.d/env.conf
fi
sudo systemctl daemon-reload
sudo systemctl enable --now alloy.service
sudo systemctl restart alloy.service
sudo systemctl is-active --quiet alloy.service
echo "Grafana Alloy enabled; local journal retention and collector resource limits installed."
