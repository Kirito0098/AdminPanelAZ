#!/usr/bin/env bash
# Ops hardening: APP_ENV in non-interactive install, sed escaping in unit render, last-wins env keys.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

fail() {
  echo "  FAIL $*" >&2
  exit 1
}

extract() {
  local file="$1" fn
  shift
  for fn in "$@"; do
    sed -n "/^${fn}() {/,/^}/p" "$file"
  done
}

SETUP_ENV_FNS="$(extract "$ROOT_DIR/install.sh" is_placeholder_secret generate_admin_password env_get env_set panel_db_file \
  panel_is_installed setup_env)"

run_setup_env() {
  local wiz_app_env="${1:-}"
  ENV_FILE="$TMP/.env" ENV_EXAMPLE="$TMP/.env.example" BACKEND_DIR="$TMP/backend" \
    NON_INTERACTIVE=true FORCE="${FORCE:-false}" ROOT_DIR="$ROOT_DIR" WIZ_APP_ENV="$wiz_app_env" \
    bash -c '
      set -euo pipefail
      source "$ROOT_DIR/scripts/env-file.sh"
      install_set_step() { :; }
      log() { :; }
      warn() { :; }
      die() { echo "DIE $*" >&2; exit 1; }
      install_controller_selected() { return 0; }
      wiz_config_active() { return 1; }
      apply_wiz_env_settings() { :; }
      apply_wiz_scenario_preset() { :; }
      ensure_backend_data_dirs() { :; }
      random_hex() { printf "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789\n"; }
      generate_admin_password() { echo "StrongPass123"; }
      eval "$1"
      setup_env
    ' bash "$SETUP_ENV_FNS"
}

reset_env_files() {
  rm -f "$TMP/.env"
  printf 'APP_ENV=development\nSECRET_KEY=change-me-in-production-use-long-random-string\nDEFAULT_ADMIN_USERNAME=admin\nDEFAULT_ADMIN_PASSWORD=\n' \
    >"$TMP/.env.example"
}

echo "[test] неинтерактивная установка без .env ставит APP_ENV=production"
reset_env_files
run_setup_env >/dev/null
grep -qx 'APP_ENV=production' "$TMP/.env" || fail "APP_ENV=$(grep '^APP_ENV=' "$TMP/.env" || true)"

echo "[test] явный WIZ_APP_ENV=development уважается и в неинтерактивной ветке"
reset_env_files
run_setup_env development >/dev/null
grep -qx 'APP_ENV=development' "$TMP/.env" || fail "APP_ENV=$(grep '^APP_ENV=' "$TMP/.env" || true)"

echo "[test] повторная неинтерактивная установка не перетирает существующий APP_ENV"
reset_env_files
printf 'APP_ENV=production\nSECRET_KEY=existing-real-secret-0123456789abcdef\n' >"$TMP/.env"
run_setup_env >/dev/null
grep -qx 'APP_ENV=production' "$TMP/.env" || fail "APP_ENV=$(grep '^APP_ENV=' "$TMP/.env" || true)"

echo "[test] systemd_unit_render экранирует \\ & | в путях, пользователе и группе"
printf '%s\n' \
  'WorkingDirectory=/opt/AdminPanelAZ/backend' \
  'Environment=ADMINPANELAZ_STATE_DIR=/var/lib/adminpanelaz' \
  'User=root' \
  'Group=root' >"$TMP/unit.tpl"
out="$(bash -c '
  set -euo pipefail
  UNIT_ROOT="/srv/a&b|c\\d"
  INSTALL_USER="us&er|na\\me"
  INSTALL_GROUP="gr&ou|p\\x"
  source "$1"
  systemd_unit_render "$2" /var/lib/adminpanelaz "/var/lib/st&ate|dir\\x"
' bash "$ROOT_DIR/scripts/systemd-unit-lib.sh" "$TMP/unit.tpl")"
grep -qxF 'WorkingDirectory=/srv/a&b|c\d/backend' <<<"$out" || fail "UNIT_ROOT: $out"
grep -qxF 'Environment=ADMINPANELAZ_STATE_DIR=/var/lib/st&ate|dir\x' <<<"$out" || fail "state_dir: $out"
grep -qxF 'User=us&er|na\me' <<<"$out" || fail "user: $out"
grep -qxF 'Group=gr&ou|p\x' <<<"$out" || fail "group: $out"

echo "[test] рендер unit'а node agent экранирует порт в дополнительной подстановке"
out="$(INSTALL_FROM_INSTALL_SH=1 ADMINPANELAZ_UNIT_ROOT="$TMP/fake-root" NODE_AGENT_PORT='91&00' \
  NODE_AGENT_STATE_DIR="$TMP/node-state" UNIT_RENDER_ONLY=1 \
  bash "$ROOT_DIR/scripts/install-node-systemd.sh" 2>/dev/null)"
grep -qxF 'Environment=NODE_AGENT_PORT=91&00' <<<"$out" || fail "порт: $out"

echo "[test] persist_agent_api_key читает последний ключ в env-файле"
printf 'NODE_AGENT_API_KEY=change-me-node-agent-key\nNODE_AGENT_API_KEY=rotated-real-key-0123456789\n' >"$TMP/agent.env"
bash -c '
  set -euo pipefail
  source "$1"
  persist_agent_api_key "$2" NODE_AGENT_API_KEY "incoming-old-key-012345678901"
' bash "$ROOT_DIR/scripts/lib-agent-key.sh" "$TMP/agent.env"
grep -qx 'NODE_AGENT_API_KEY=rotated-real-key-0123456789' "$TMP/agent.env" \
  || fail "ротированный ключ затёрт: $(cat "$TMP/agent.env")"
[[ "$(grep -c '^NODE_AGENT_API_KEY=' "$TMP/agent.env")" == 1 ]] || fail "ключ продублирован"

echo "[test] persist_agent_api_key заменяет последний плейсхолдер и убирает дубли"
printf 'NODE_AGENT_API_KEY=old-real-key-0123456789abcdef\nNODE_AGENT_API_KEY=change-me-node-agent-key\n' >"$TMP/agent.env"
bash -c '
  set -euo pipefail
  source "$1"
  persist_agent_api_key "$2" NODE_AGENT_API_KEY "incoming-new-key-012345678901"
' bash "$ROOT_DIR/scripts/lib-agent-key.sh" "$TMP/agent.env"
grep -qx 'NODE_AGENT_API_KEY=incoming-new-key-012345678901' "$TMP/agent.env" \
  || fail "плейсхолдер не заменён: $(cat "$TMP/agent.env")"
[[ "$(grep -c '^NODE_AGENT_API_KEY=' "$TMP/agent.env")" == 1 ]] || fail "ключ продублирован"

echo "All ops security checks passed."
