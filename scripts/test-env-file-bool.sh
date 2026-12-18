#!/usr/bin/env bash
# scripts/env-file.sh: единый набор булевых значений для .env-флагов (true/1/yes/on) и чтение
# флага по последнему присваиванию ключа.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# shellcheck source=scripts/env-file.sh
source "$ROOT_DIR/scripts/env-file.sh"

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

ENV="$TMP_DIR/.env"

echo "[test] env_file_bool: истинный набор без учёта регистра"
for value in true TRUE On yes 1 '"true"' "'on'"; do
  printf 'FLAG=%s\n' "$value" >"$ENV"
  if env_file_bool "$ENV" FLAG; then ok "FLAG=$value → true"; else bad "FLAG=$value должен быть true"; fi
done

echo "[test] env_file_bool: прочие значения — ложь"
for value in false FALSE off no 0 '' enabled maybe; do
  printf 'FLAG=%s\n' "$value" >"$ENV"
  if env_file_bool "$ENV" FLAG; then bad "FLAG=$value должен быть false"; else ok "FLAG=$value → false"; fi
done

echo "[test] env_file_bool: последнее присваивание ключа решает"
printf 'FLAG=true\nFLAG=false\n' >"$ENV"
if env_file_bool "$ENV" FLAG; then bad "должно читаться последнее значение"; else ok "последнее значение ложно"; fi
printf 'FLAG=false\nFLAG=on\n' >"$ENV"
if env_file_bool "$ENV" FLAG; then ok "последнее значение истинно"; else bad "последнее значение должно быть истинным"; fi

echo "[test] env_file_bool: отсутствующий ключ берёт значение по умолчанию"
printf 'OTHER=1\n' >"$ENV"
if env_file_bool "$ENV" FLAG true; then ok "по умолчанию true"; else bad "по умолчанию должно быть true"; fi
if env_file_bool "$ENV" FLAG; then bad "по умолчанию должно быть false"; else ok "по умолчанию false"; fi
if env_file_bool "$TMP_DIR/absent.env" FLAG yes; then ok "нет файла — значение по умолчанию"; else bad "нет файла: ожидалось true"; fi

echo "[test] env_bool_is_true: разбор значения"
for value in true 1 yes on ON Yes; do
  if env_bool_is_true "$value"; then ok "'$value' истинно"; else bad "'$value' должно быть истинно"; fi
done
for value in false 0 no off '' 2; do
  if env_bool_is_true "$value"; then bad "'$value' должно быть ложно"; else ok "'$value' ложно"; fi
done

echo
echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
