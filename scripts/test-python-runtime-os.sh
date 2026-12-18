#!/usr/bin/env bash
# python-runtime.sh: порядок веток Python зависит от ОС (первой — та, что есть в официальном apt),
# а разрешённый набор одинаков везде: venv на 3.12/3.13/3.14 сохраняется.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

pass=0
fail=0
ok() { echo "  ok: $1"; pass=$((pass + 1)); }
bad() { echo "  FAIL: $1" >&2; fail=$((fail + 1)); }

order_for() {
  local id="$1" version_id="$2" file="$TMP/os-release-$1-$2"
  printf 'ID=%s\nVERSION_ID="%s"\n' "$id" "$version_id" >"$file"
  ADMINPANELAZ_OS_RELEASE="$file" bash -c '
    set -euo pipefail
    source "$1"
    ap_python_candidate_versions | paste -sd " " -
  ' bash "$ROOT_DIR/scripts/python-runtime.sh"
}

check_order() {
  local id="$1" version_id="$2" want="$3" got
  got="$(order_for "$id" "$version_id")"
  if [[ "$got" == "$want" ]]; then
    ok "$id $version_id → $want"
  else
    bad "$id $version_id: ждали «$want», получили «$got»"
  fi
}

echo "[test] порядок веток Python по ОС"
check_order ubuntu 24.04 "3.12 3.13 3.14"
check_order ubuntu 24.10 "3.12 3.13 3.14"
check_order ubuntu 25.10 "3.13 3.12 3.14"
check_order ubuntu 26.04 "3.14 3.13 3.12"
check_order ubuntu 26.10 "3.14 3.13 3.12"
check_order debian 13 "3.13 3.12 3.14"
check_order debian "" "3.13 3.12 3.14"

echo "[test] отсутствующий os-release — порядок по умолчанию"
got="$(ADMINPANELAZ_OS_RELEASE="$TMP/missing" bash -c 'source "$1"; ap_python_candidate_versions | paste -sd " " -' \
  bash "$ROOT_DIR/scripts/python-runtime.sh")"
[[ "$got" == "3.13 3.12 3.14" ]] && ok "без os-release → 3.13 3.12 3.14" || bad "без os-release: «$got»"

echo "[test] venv на любой разрешённой ветке сохраняется, 3.11 и 3.15 — нет"
printf 'ID=ubuntu\nVERSION_ID="24.04"\n' >"$TMP/os-release-allowed"
for ver in 3.12.3 3.13.5 3.14.4; do
  if ADMINPANELAZ_OS_RELEASE="$TMP/os-release-allowed" bash -c 'source "$1"; ap_python_version_allowed "$2"' \
    bash "$ROOT_DIR/scripts/python-runtime.sh" "$ver"; then
    ok "$ver разрешён"
  else
    bad "$ver не разрешён"
  fi
done
for ver in 3.11.2 3.15.0; do
  if ADMINPANELAZ_OS_RELEASE="$TMP/os-release-allowed" bash -c 'source "$1"; ap_python_version_allowed "$2"' \
    bash "$ROOT_DIR/scripts/python-runtime.sh" "$ver"; then
    bad "$ver разрешён"
  else
    ok "$ver отклонён"
  fi
done

echo "[test] python-runtime-os: passed=$pass failed=$fail"
[[ "$fail" -eq 0 ]]
