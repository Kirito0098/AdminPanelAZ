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

echo "[test] ap_ensure_venv: подходит и не первая ветка списка, окружение удалённого Python пересоздаётся"
# Подставной python: печатает версию, а -m venv кладёт рядом такой же python.
mkdir -p "$TMP/bin" "$TMP/venv/bin"
cat >"$TMP/bin/python3.12" <<'EOF'
#!/usr/bin/env bash
if [[ "$1" == -m ]]; then
  [[ "${NO_VENV_PKG:-0}" != 1 ]] || { mkdir -p "$3/bin"; cp "$0" "$3/bin/python"; exit 1; }
  mkdir -p "$3/bin" && cp "$0" "$3/bin/python"
else
  echo 3.12.3
fi
EOF
chmod +x "$TMP/bin/python3.12"
printf 'ID=debian\nVERSION_ID="13"\n' >"$TMP/os-debian"
ensure_venv() {
  ADMINPANELAZ_OS_RELEASE="$TMP/os-debian" ADMINPANELAZ_PYTHON_BIN="$TMP/bin/python3.12" bash -c '
    set -euo pipefail
    source "$1"
    ap_ensure_venv "$2"
    echo "active=$ADMINPANELAZ_PYTHON_VERSION"
  ' bash "$ROOT_DIR/scripts/python-runtime.sh" "$TMP/venv" >"$TMP/venv.out" 2>&1
}
ln -s /nonexistent/python3.12 "$TMP/venv/bin/python"
if ensure_venv && grep -qx "active=3.12" "$TMP/venv.out" && [[ -x "$TMP/venv/bin/python" ]]; then
  ok "Debian 13 с Python 3.12"
else
  bad "venv не создан: $(cat "$TMP/venv.out")"
fi
rm -rf "$TMP/venv"
if ! NO_VENV_PKG=1 ensure_venv && [[ ! -e "$TMP/venv" ]]; then
  ok "неудачное создание не оставляет полупустое окружение"
else
  bad "осталось окружение без pip: $(cat "$TMP/venv.out")"
fi

mkdir -p "$TMP/venv/bin"
cp "$TMP/bin/python3.12" "$TMP/venv/bin/python"
if ensure_venv && ! grep -q "venv OK" "$TMP/venv.out"; then
  ok "окружение без pip создаётся заново"
else
  bad "окружение без pip принято за готовое: $(cat "$TMP/venv.out")"
fi

echo "[test] ap_apt_get update ждёт занятый apt, другую ошибку отдаёт сразу"
apt_update() {
  : >"$TMP/apt.log"
  APT_ERROR="$1" APT_LOG="$TMP/apt.log" APT_LOCK_RETRY_DELAY=1 APT_LOCK_WAIT_SECONDS=30 bash -c '
    source "$1"
    sleep() { :; }
    apt-get() {
      echo x >>"$APT_LOG"
      [[ "$(wc -l <"$APT_LOG")" -lt 3 ]] || return 0
      echo "$APT_ERROR" >&2
      return 100
    }
    ap_apt_get update -qq
  ' bash "$ROOT_DIR/scripts/system-packages.sh" >/dev/null 2>&1
}
if apt_update "E: Could not get lock /var/lib/apt/lists/lock" && [[ "$(wc -l <"$TMP/apt.log")" == 3 ]]; then
  ok "дождались блокировки"
else
  bad "блокировка: попыток $(wc -l <"$TMP/apt.log")"
fi
if ! apt_update "E: The repository is not signed" && [[ "$(wc -l <"$TMP/apt.log")" == 1 ]]; then
  ok "другая ошибка — без повторов"
else
  bad "другая ошибка: попыток $(wc -l <"$TMP/apt.log")"
fi

echo "[test] python-runtime-os: passed=$pass failed=$fail"
[[ "$fail" -eq 0 ]]
