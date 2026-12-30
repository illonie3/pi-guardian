#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_USER="${SUDO_USER:-$USER}"
SYSTEMD_DIR="/etc/systemd/system"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required." >&2
  exit 1
fi

python3 -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ required"'

if [ ! -f "$REPO_DIR/.env" ]; then
  cp "$REPO_DIR/.env.example" "$REPO_DIR/.env"
  chmod 600 "$REPO_DIR/.env"
  echo "Created $REPO_DIR/.env from .env.example (chmod 600). Edit it before enabling production alerts."
fi

mkdir -p "$REPO_DIR/backups" "$REPO_DIR/state"
if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ]; then
  chown "${TARGET_USER}:${TARGET_USER}" "$REPO_DIR/.env" "$REPO_DIR/backups" "$REPO_DIR/state"
fi

for unit in \
  pi-guardian-watchdog.service \
  pi-guardian-watchdog.timer \
  pi-guardian-backup.service \
  pi-guardian-backup.timer; do
  sed \
    -e "s|__USER__|${TARGET_USER}|g" \
    -e "s|__INSTALL_DIR__|${REPO_DIR}|g" \
    "$REPO_DIR/systemd/$unit" | sudo tee "$SYSTEMD_DIR/$unit" >/dev/null
done

sudo systemctl daemon-reload
sudo systemctl enable --now pi-guardian-watchdog.timer pi-guardian-backup.timer

echo "Installed and enabled pi-guardian timers for user '${TARGET_USER}' in '${REPO_DIR}'."
systemctl list-timers --all "pi-guardian-*" --no-pager
