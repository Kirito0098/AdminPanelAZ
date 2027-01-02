#!/usr/bin/env bash
# Служебный скрипт: вызывается из install.sh. Для установки используйте: sudo ./install.sh
set -euo pipefail

if [[ "${INSTALL_FROM_INSTALL_SH:-}" != "1" ]]; then
  echo "[install-systemd] ВНИМАНИЕ: единая установка — sudo ./install.sh" >&2
  echo "[install-systemd] Этот скрипт — служебный (systemd unit). Мастер установки в install.sh." >&2
fi

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE_NAME="adminpanelaz"
UNIT_SRC="$ROOT_DIR/systemd/${SERVICE_NAME}.service"
UNIT_DST="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}/${SERVICE_NAME}.service"
INSTALL_USER="${INSTALL_USER:-root}"
INSTALL_GROUP="${INSTALL_GROUP:-$(id -gn "$INSTALL_USER" 2>/dev/null || echo root)}"

log() {
  echo "[install-systemd] $*"
}

UNIT_ROOT="${ADMINPANELAZ_UNIT_ROOT:-$ROOT_DIR}"
STATE_DIR="${ADMINPANELAZ_STATE_DIR:-/var/lib/adminpanelaz}"

# shellcheck source=scripts/systemd-unit-lib.sh
source "$ROOT_DIR/scripts/systemd-unit-lib.sh"

render_unit() {
  systemd_unit_render "$UNIT_SRC" /var/lib/adminpanelaz "$STATE_DIR"
}

render_publication_unit() {
  systemd_unit_render "$ROOT_DIR/systemd/adminpanelaz-publication.service" /var/lib/adminpanelaz "$STATE_DIR"
}

# Unit на пробу (предпросмотр полного обновления): только stdout, без root и записей.
if [[ "${UNIT_RENDER_ONLY:-}" == 1 ]]; then
  if [[ "${UNIT_RENDER_PUBLICATION:-}" == 1 ]]; then
    render_publication_unit
  else
    render_unit
  fi
  exit 0
fi

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo $0"
  exit 1
fi

if [[ ! -f "$UNIT_SRC" ]]; then
  echo "Missing unit template: $UNIT_SRC"
  exit 1
fi

chmod +x "$ROOT_DIR/scripts/systemd-exec-panel.sh" 2>/dev/null || true

mkdir -p "$STATE_DIR/logs" "$STATE_DIR/run"
chown -R "$INSTALL_USER:$INSTALL_GROUP" "$STATE_DIR"

log "Installing $UNIT_DST"
render_unit >"$UNIT_DST"
render_publication_unit >"${UNIT_DST%.service}-publication.service"

systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl enable adminpanelaz-publication.service

log "Installed and enabled $SERVICE_NAME"
log "Start:   systemctl start $SERVICE_NAME"
log "Status:  systemctl status $SERVICE_NAME"
log "Logs:    journalctl -u $SERVICE_NAME -f"
log "         $STATE_DIR/logs/"
