#!/usr/bin/env bash
# scripts/env_defaults.sh: значения по умолчанию дописываются в .env без склейки с последней
# строкой (файл без завершающего перевода строки) и не перетирают заданные ключи.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

ENV_FILE="$TMP_DIR/.env"
export ENV_FILE

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

# shellcheck source=scripts/env_defaults.sh
source "$ROOT_DIR/scripts/env_defaults.sh"
# shellcheck source=scripts/env-file.sh
source "$ROOT_DIR/scripts/env-file.sh"

echo "[test] .env без завершающего перевода строки: новые ключи не склеиваются"
printf 'EXISTING=1' >"$ENV_FILE"
ensure_env_defaults
[[ "$(env_file_get "$ENV_FILE" EXISTING)" == "1" ]] \
  && ok "последний ключ файла не испорчен" || bad "EXISTING=$(env_file_get "$ENV_FILE" EXISTING)"
[[ "$(env_file_get "$ENV_FILE" TRAFFIC_SYNC_ENABLED)" == "true" ]] \
  && ok "значение по умолчанию читается" || bad "TRAFFIC_SYNC_ENABLED не записался"
[[ "$(grep -c '^TRAFFIC_SYNC_ENABLED=' "$ENV_FILE")" == 1 ]] \
  && ok "ключ записан одной строкой" || bad "ключ размножился или склеился"

echo "[test] заданные ключи не перетираются"
printf 'TRAFFIC_SYNC_ENABLED=false\nAPP_ENV=production' >"$ENV_FILE"
ensure_env_defaults
[[ "$(env_file_get "$ENV_FILE" TRAFFIC_SYNC_ENABLED)" == "false" ]] \
  && ok "заданный ключ сохранён" || bad "TRAFFIC_SYNC_ENABLED=$(env_file_get "$ENV_FILE" TRAFFIC_SYNC_ENABLED)"
[[ "$(env_file_get "$ENV_FILE" APP_ENV)" == "production" ]] \
  && ok "APP_ENV из файла сохранён" || bad "APP_ENV=$(env_file_get "$ENV_FILE" APP_ENV)"
[[ "$(grep -c '^TRAFFIC_SYNC_ENABLED=' "$ENV_FILE")" == 1 ]] \
  && ok "без дублей ключа" || bad "ключ задублирован"

echo "[test] повторный вызов ничего не меняет"
before="$(sha256sum <"$ENV_FILE")"
ensure_env_defaults
[[ "$(sha256sum <"$ENV_FILE")" == "$before" ]] && ok "файл идемпотентен" || bad "файл изменился"

echo
echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
