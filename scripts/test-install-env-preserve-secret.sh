#!/usr/bin/env bash
# Переустановка (--force / мастер) не должна менять SECRET_KEY: им зашифрованы ключи узлов и 2FA в БД.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

extract_functions() {
  local fn
  for fn in "$@"; do
    sed -n "/^${fn}() {/,/^}/p" "$ROOT_DIR/install.sh"
  done
}

run_reset() {
  ENV_FILE="$TMP_DIR/.env" ENV_EXAMPLE="$TMP_DIR/.env.example" bash -c '
    set -euo pipefail
    log() { :; }
    source "$2"
    eval "$1"
    reset_env_from_example
  ' bash "$(extract_functions env_get env_set is_placeholder_secret reset_env_from_example)" "$ROOT_DIR/scripts/env-file.sh"
}

printf 'SECRET_KEY=change-me-in-production-use-long-random-string\nAPP_ENV=development\n' >"$TMP_DIR/.env.example"

echo "[test] reset_env_from_example сохраняет существующий SECRET_KEY"
printf 'SECRET_KEY=existing-real-secret-0123456789abcdef\nAPP_ENV=production\nDOMAIN=old.example\nDATABASE_URL=sqlite:////srv/az.db\n' >"$TMP_DIR/.env"
run_reset
grep -qx 'DATABASE_URL=sqlite:////srv/az.db' "$TMP_DIR/.env" || { echo "  FAIL после сброса панель открыла бы пустую базу" >&2; exit 1; }
grep -qx 'SECRET_KEY=existing-real-secret-0123456789abcdef' "$TMP_DIR/.env"
grep -qx 'APP_ENV=development' "$TMP_DIR/.env"
if grep -q '^DOMAIN=' "$TMP_DIR/.env"; then
  echo "  FAIL остальные значения должны сбрасываться к .env.example" >&2
  exit 1
fi
echo "  OK"

echo "[test] reset_env_from_example не переносит плейсхолдер SECRET_KEY"
printf 'SECRET_KEY=change-me\n' >"$TMP_DIR/.env"
run_reset
grep -qx 'SECRET_KEY=change-me-in-production-use-long-random-string' "$TMP_DIR/.env"
echo "  OK"

echo "[test] резервная копия .env при переустановке доступна только владельцу"
mkdir -p "$TMP_DIR/root/backend"
printf 'SECRET_KEY=existing-real-secret-0123456789abcdef\n' >"$TMP_DIR/root/backend/.env"
chmod 644 "$TMP_DIR/root/backend/.env"
ROOT_DIR_UNDER_TEST="$TMP_DIR/root" bash -c '
  set -euo pipefail
  log() { :; }
  ROOT_DIR="$ROOT_DIR_UNDER_TEST"
  ENV_FILE="$ROOT_DIR/backend/.env"
  NODE_ENV_FILE="$ROOT_DIR/backend/node_agent.env"
  PROXY_ENV_FILE="$ROOT_DIR/backend/proxy_agent.env"
  eval "$1"
  backup_env_for_reinstall
  [[ "$(stat -c %a "$ROOT_DIR/.reinstall-backup")" == 700 ]]
  [[ "$(stat -c %a "$ENV_BACKUP_DIR/.env")" == 600 ]]
' bash "$(extract_functions backup_env_for_reinstall)"
echo "  OK"

echo "[test] setup_env ограничивает права backend/.env до 600"
setup_env_body="$(sed -n '/^setup_env() {/,/^}/p' "$ROOT_DIR/install.sh")"
if ! grep -qF 'chmod 600 "$ENV_FILE"' <<<"$setup_env_body"; then
  echo "  FAIL setup_env не выполняет chmod 600 \"\$ENV_FILE\"" >&2
  exit 1
fi
echo "  OK"

# run_setup_env — setup_env целиком в неинтерактивном режиме, без WIZ_*.
run_setup_env() {
  ENV_FILE="$TMP_DIR/.env" ENV_EXAMPLE="$TMP_DIR/.env.example" BACKEND_DIR="$TMP_DIR/backend" bash -c '
    set -euo pipefail
    log() { :; }
    install_set_step() { :; }
    install_controller_selected() { return 0; }
    wiz_config_active() { return 1; }
    ensure_backend_data_dirs() { :; }
    random_hex() { echo 0123456789abcdef0123456789abcdef; }
    generate_admin_password() { echo Generated1; }
    ROOT_DIR=/nonexistent
    NON_INTERACTIVE=true FORCE=false
    source "$2"
    eval "$1"
    setup_env
  ' bash "$(extract_functions env_get env_set is_placeholder_secret panel_db_file panel_is_installed setup_env)" "$ROOT_DIR/scripts/env-file.sh"
}

echo "[test] повторная неинтерактивная установка не меняет настройки работающей панели"
mkdir -p "$TMP_DIR/backend/data"
: >"$TMP_DIR/backend/data/adminpanel.db"
printf 'SECRET_KEY=existing-real-secret-0123456789abcdef\nBACKEND_HOST=0.0.0.0\nCORS_ORIGINS=https://panel.example\nLOCAL_ANTIZAPRET_ENABLED=true\nAPP_ENV=production\n' \
  >"$TMP_DIR/.env"
cp "$TMP_DIR/.env" "$TMP_DIR/.env.before"
run_setup_env
diff "$TMP_DIR/.env.before" "$TMP_DIR/.env" || { echo "  FAIL .env изменён" >&2; exit 1; }
echo "  OK"

echo "[test] без базы это прерванная первая установка: .env дозаполняется"
rm -f "$TMP_DIR/backend/data/adminpanel.db"
run_setup_env
grep -qx 'DEFAULT_ADMIN_PASSWORD=Generated1' "$TMP_DIR/.env"
echo "  OK"
