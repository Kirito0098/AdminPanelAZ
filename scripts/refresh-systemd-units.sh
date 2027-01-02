#!/usr/bin/env bash
# Переустановка установленных systemd unit’ов из шаблонов репо (после git pull / UI «Обновить»).
# Не перезапускает сервисы — caller делает systemctl restart.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/env-file.sh
source "$ROOT_DIR/scripts/env-file.sh"
UNIT_DIR="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}"
PANEL_UNIT="$UNIT_DIR/adminpanelaz.service"
NODE_UNIT="$UNIT_DIR/adminpanelaz-node.service"
PROXY_UNIT="$UNIT_DIR/adminpanelaz-proxy.service"
DO_PANEL="${REFRESH_PANEL:-1}"
DO_NODE="${REFRESH_NODE:-1}"
DO_PROXY="${REFRESH_PROXY:-1}"
PREVIEW="${REFRESH_PREVIEW:-0}"

log() {
  [[ "$PREVIEW" == 1 ]] || echo "[refresh-systemd] $*"
}

if [[ "$PREVIEW" != 1 && "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

_unit_field() {
  local unit="$1" key="$2"
  [[ -f "$unit" ]] || return 0
  sed -n "s/^${key}=//p" "$unit" | head -1
}

_unit_env() {
  local unit="$1" key="$2"
  [[ -f "$unit" ]] || return 0
  sed -n "s/^Environment=${key}=//p" "$unit" | head -1
}

_env_file_value() {
  env_file_get "$1" "$2"
}

_export_args() {
  local pair
  for pair in "$@"; do
    export "${pair%%=*}=${pair#*=}"
  done
}

# _install <установленный unit> <установщик> [ПЕРЕМЕННАЯ=значение…]. REFRESH_PREVIEW=1 — не ставить, а напечатать
# имя службы, если собранный заново unit отличается от установленного.
_install() {
  local unit="$1" script="$2" rendered
  shift 2
  if [[ "$PREVIEW" != 1 ]]; then
    (
      _export_args "$@"
      "$script"
    )
    return
  fi
  rendered="$(
    _export_args "$@"
    UNIT_RENDER_ONLY=1 "$script"
  )"
  if [[ ! -f "$unit" || "$rendered" != "$(cat "$unit")" ]]; then
    basename "$unit" .service
  fi
}

refreshed=0

if [[ "$DO_PANEL" == "1" && -f "$PANEL_UNIT" ]]; then
  user="$(_unit_field "$PANEL_UNIT" User)"
  group="$(_unit_field "$PANEL_UNIT" Group)"
  state="$(_unit_env "$PANEL_UNIT" ADMINPANELAZ_STATE_DIR)"
  log "Обновление unit adminpanelaz из шаблона репо…"
  panel_args=(
    INSTALL_FROM_INSTALL_SH=1
    INSTALL_USER="${user:-root}"
    INSTALL_GROUP="${group:-root}"
    ADMINPANELAZ_STATE_DIR="${state:-/var/lib/adminpanelaz}"
  )
  _install "$PANEL_UNIT" "$ROOT_DIR/scripts/install-systemd.sh" "${panel_args[@]}" UNIT_RENDER_PUBLICATION=0
  # При установке один вызов пишет оба файла, при сравнении каждый нужен отдельно.
  if [[ "$PREVIEW" == 1 ]]; then
    _install "$UNIT_DIR/adminpanelaz-publication.service" "$ROOT_DIR/scripts/install-systemd.sh" \
      "${panel_args[@]}" UNIT_RENDER_PUBLICATION=1
  fi
  refreshed=1
fi

if [[ "$DO_NODE" == "1" && -f "$NODE_UNIT" ]]; then
  user="$(_unit_field "$NODE_UNIT" User)"
  group="$(_unit_field "$NODE_UNIT" Group)"
  state="$(_unit_env "$NODE_UNIT" NODE_AGENT_STATE_DIR)"
  port="$(_unit_env "$NODE_UNIT" NODE_AGENT_PORT)"
  api_key="$(_unit_env "$NODE_UNIT" NODE_AGENT_API_KEY)"
  node_env="$ROOT_DIR/backend/node_agent.env"
  if [[ -z "$api_key" || "$api_key" == "change-me-node-agent-key" ]]; then
    api_key="$(_env_file_value "$node_env" NODE_AGENT_API_KEY)"
  fi
  if [[ -z "$port" ]]; then
    port="$(_env_file_value "$node_env" NODE_AGENT_PORT)"
  fi
  log "Обновление unit adminpanelaz-node из шаблона репо…"
  _install "$NODE_UNIT" "$ROOT_DIR/scripts/install-node-systemd.sh" \
    INSTALL_FROM_INSTALL_SH=1 \
    INSTALL_USER="${user:-root}" \
    INSTALL_GROUP="${group:-root}" \
    NODE_AGENT_STATE_DIR="${state:-/var/lib/adminpanelaz-node}" \
    NODE_AGENT_PORT="${port:-9100}" \
    NODE_AGENT_API_KEY="${api_key:-change-me-node-agent-key}"
  refreshed=1
fi

if [[ "$DO_PROXY" == "1" && -f "$PROXY_UNIT" ]]; then
  user="$(_unit_field "$PROXY_UNIT" User)"
  group="$(_unit_field "$PROXY_UNIT" Group)"
  state="$(_unit_env "$PROXY_UNIT" PROXY_AGENT_STATE_DIR)"
  port="$(_unit_env "$PROXY_UNIT" PROXY_AGENT_PORT)"
  api_key="$(_unit_env "$PROXY_UNIT" PROXY_AGENT_API_KEY)"
  proxy_env="$ROOT_DIR/backend/proxy_agent.env"
  if [[ -z "$api_key" || "$api_key" == "change-me-proxy-agent-key" ]]; then
    api_key="$(_env_file_value "$proxy_env" PROXY_AGENT_API_KEY)"
  fi
  if [[ -z "$port" ]]; then
    port="$(_env_file_value "$proxy_env" PROXY_AGENT_PORT)"
  fi
  log "Обновление unit adminpanelaz-proxy из шаблона репо…"
  _install "$PROXY_UNIT" "$ROOT_DIR/scripts/install-proxy-systemd.sh" \
    INSTALL_FROM_INSTALL_SH=1 \
    INSTALL_USER="${user:-root}" \
    INSTALL_GROUP="${group:-root}" \
    PROXY_AGENT_STATE_DIR="${state:-/var/lib/adminpanelaz-proxy}" \
    PROXY_AGENT_PORT="${port:-9101}" \
    PROXY_AGENT_API_KEY="${api_key:-change-me-proxy-agent-key}"
  refreshed=1
fi

# Общая точка обновлений из терминала и из панели: старые установки получают hook certbot здесь.
if [[ "$DO_PANEL" == "1" && "$PREVIEW" != 1 && -f "$PANEL_UNIT" ]]; then
  bash "$ROOT_DIR/scripts/certbot-deploy-hook.sh" --install || log "Hook certbot не установлен"
fi

if [[ "$refreshed" -eq 0 ]]; then
  log "Установленных unit’ов не найдено — пропуск"
else
  log "daemon-reload уже выполнен install-скриптами"
fi
