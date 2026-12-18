#!/usr/bin/env bash
# uninstall.sh, запущенный через симлинк (sudo ln -s …/scripts/uninstall.sh /usr/local/bin/apaz-uninstall),
# обязан находить корень проекта по реальному файлу, а не по каталогу симлинка: иначе --purge выполнит
# rm -rf каталога символической ссылки (/usr/local). Вторая защита: --purge отказывается удалять каталог
# без маркеров проекта (backend/app/main.py и scripts/uninstall.sh) — копия скрипта вне проекта.
# Тест запускает настоящий скрипт: id, systemctl, nginx, rm и rmdir подменены и только пишут в журнал,
# поэтому на сервере ничего не удаляется и не перезапускается.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
# UNINSTALL_SH — проверяемый скрипт: подмена нужна, чтобы прогнать тест на версии до исправления.
UNINSTALL_SH="${UNINSTALL_SH:-$ROOT_DIR/scripts/uninstall.sh}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export CALLS="$TMP/calls.log"
export ADMINPANELAZ_MENU_LINK="$TMP/bin/adminpanelaz"
LINK="$TMP/bin/apaz-uninstall"

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

# make_root <каталог> [nomarkers]: копия проекта; с nomarkers — без backend/app/main.py.
make_root() {
  local root="$1" markers="${2:-}"
  mkdir -p "$root/scripts" "$root/backend/app"
  cp "$UNINSTALL_SH" "$root/scripts/uninstall.sh"
  cp "$ROOT_DIR/scripts/console-command.sh" "$root/scripts/"
  [[ "$markers" == nomarkers ]] || : >"$root/backend/app/main.py"
  printf 'DOMAIN=panel.example.com\n' >"$root/backend/.env"
  chmod +x "$root/scripts/uninstall.sh"
}

mkdir -p "$TMP/bin"
cat >"$TMP/bin/id" <<'EOF'
#!/usr/bin/env bash
echo 0
EOF
cat >"$TMP/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
echo "systemctl $*" >>"$CALLS"
EOF
cat >"$TMP/bin/nginx" <<'EOF'
#!/usr/bin/env bash
echo "nginx $*" >>"$CALLS"
EOF
cat >"$TMP/bin/rm" <<'EOF'
#!/usr/bin/env bash
echo "rm $*" >>"$CALLS"
EOF
cat >"$TMP/bin/rmdir" <<'EOF'
#!/usr/bin/env bash
echo "rmdir $*" >>"$CALLS"
EOF
chmod +x "$TMP"/bin/{id,systemctl,nginx,rm,rmdir}

# run_purge <корень>: симлинк $LINK -> <корень>/scripts/uninstall.sh, запуск $LINK --purge --skip-confirm.
run_purge() {
  local root="$1"
  ln -sfn "$root/scripts/uninstall.sh" "$LINK"
  ln -sfn "$root/scripts/adminpanel-menu.sh" "$ADMINPANELAZ_MENU_LINK"
  : >"$CALLS"
  set +e
  PATH="$TMP/bin:$PATH" bash "$LINK" --purge --skip-confirm >"$TMP/out" 2>&1
  rc=$?
  set -e
}

echo "[test] запуск через симлинк: --purge удаляет настоящий корень проекта"
PROJECT="$TMP/project"
make_root "$PROJECT"
run_purge "$PROJECT"
[[ "$rc" -eq 0 ]] && ok "код 0" || bad "код $rc: $(cat "$TMP/out")"
grep -qxF "rm -rf $PROJECT" "$CALLS" && ok "rm -rf настоящего корня" || bad "журнал: $(tr '\n' ';' <"$CALLS")"
if grep -qxF "rm -rf $TMP" "$CALLS"; then
  bad "rm -rf каталога симлинка ($TMP)"
else
  ok "каталог симлинка не удаляется"
fi
outside="$(grep '^rm -rf ' "$CALLS" | grep -vxF "rm -rf $PROJECT" || true)"
[[ -z "$outside" ]] && ok "других rm -rf нет" || bad "лишние rm -rf: $outside"
grep -qF "Удаление каталога проекта $PROJECT" "$TMP/out" && ok "сообщение называет настоящий корень" \
  || bad "вывод: $(cat "$TMP/out")"
grep -qF "Удалена команда $ADMINPANELAZ_MENU_LINK" "$TMP/out" && ok "команда adminpanelaz из этого корня" \
  || bad "вывод: $(cat "$TMP/out")"

echo "[test] в каталоге нет маркеров проекта: --purge отказывает и не удаляет каталог"
STRANGER="$TMP/stranger"
make_root "$STRANGER" nomarkers
run_purge "$STRANGER"
[[ "$rc" -ne 0 ]] && ok "код ошибки ($rc)" || bad "код 0: отказ не должен считаться успехом"
grep -qxF "rm -rf $STRANGER" "$CALLS" && bad "каталог удалён: $(tr '\n' ';' <"$CALLS")" \
  || ok "rm -rf каталога не было"
grep -q "ВНИМАНИЕ: .*не похож на установку AdminPanelAZ" "$TMP/out" && ok "ошибка объясняет отказ" \
  || bad "нет сообщения: $(cat "$TMP/out")"

echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
