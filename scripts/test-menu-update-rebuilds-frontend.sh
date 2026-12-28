#!/usr/bin/env bash
# Обновление из консольного меню должно пересобирать интерфейс, как обновление из панели:
# иначе после git pull новый backend работает со старым собранным фронтендом.
# shellcheck disable=SC2016
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
NPM_LOG="$TMP/npm.log"
mkdir -p "$TMP/git-only-bin" "$TMP/npm-bin"
ln -s "$(command -v git)" "$TMP/git-only-bin/git"
# Меню и обновлённый --after-pull используют базовые coreutils; npm в этом окружении нет.
for tool in bash readlink dirname sed head awk cut mktemp rm mkdir cat df; do
  ln -s "$(command -v "$tool")" "$TMP/git-only-bin/$tool"
done
# npm — отдельная программа: шаги после git pull выполняет уже обновлённый скрипт в новом процессе bash.
cat >"$TMP/npm-bin/npm" <<'EOF'
#!/usr/bin/env bash
echo "npm $* @ $PWD" >>"$NPM_LOG"
[[ "$*" != "${NPM_FAIL_ON:-none}" ]]
EOF
printf '#!/usr/bin/env bash\necho "${NODE_FAKE_VERSION:-v24.0.0}"\n' >"$TMP/npm-bin/node"
# Установка Node.js здесь не удаётся: проверяется, что без неё обновление не начинается.
printf '#!/usr/bin/env bash\necho "apt-get $*" >>"$NPM_LOG"\nexit 1\n' >"$TMP/npm-bin/apt-get"
printf '#!/usr/bin/env bash\nexit 1\n' >"$TMP/npm-bin/curl"
chmod +x "$TMP/npm-bin/"*
for tool in apt-get curl; do
  ln -s "$TMP/npm-bin/$tool" "$TMP/git-only-bin/$tool"
done

git_q() { git -c user.email=t@t -c user.name=t -c init.defaultBranch=main "$@" >/dev/null 2>&1; }

# Репозиторий «origin», установка и рабочая копия разработчика для новых коммитов.
# В репозитории лежит проверяемое меню: после git pull установка запускает его с диска.
setup_repos() {
  rm -rf "${TMP:?}/origin.git" "${TMP:?}/install" "${TMP:?}/dev"
  git_q init --bare "$TMP/origin.git"
  git_q clone "$TMP/origin.git" "$TMP/dev"
  mkdir -p "$TMP/dev/frontend/src" "$TMP/dev/scripts"
  echo '{"name":"x"}' >"$TMP/dev/frontend/package.json"
  echo 'export {}' >"$TMP/dev/frontend/src/main.ts"
  cp "$ROOT_DIR/scripts/adminpanel-menu.sh" "$ROOT_DIR/scripts/env-file.sh" \
    "$ROOT_DIR/scripts/node-runtime.sh" "$ROOT_DIR/scripts/python-runtime.sh" \
    "$ROOT_DIR/scripts/system-packages.sh" "$TMP/dev/scripts/"
  echo v1 >"$TMP/dev/version"
  git_q -C "$TMP/dev" add -A
  git_q -C "$TMP/dev" commit -m v1
  git_q -C "$TMP/dev" push origin HEAD:main
  git_q clone "$TMP/origin.git" "$TMP/install"
}

new_upstream_commit() {
  echo "v$RANDOM" >"$TMP/dev/version"
  git_q -C "$TMP/dev" commit -am next
  git_q -C "$TMP/dev" push origin HEAD:main
}

# build_dist [давность]: собранный интерфейс; по умолчанию новее всех исходников
build_dist() {
  mkdir -p "$TMP/install/frontend/dist"
  echo '<html></html>' >"$TMP/install/frontend/dist/index.html"
  touch -d "${1:-now}" "$TMP/install/frontend/dist/index.html"
  if [[ -z "${1:-}" ]]; then
    find "$TMP/install/frontend" -path "$TMP/install/frontend/dist" -prune -o -type f -exec touch -d '-1 hour' {} +
  fi
}

# run_update [npm-доступен] [код] — код с функциями меню (по умолчанию panel_update) в отдельном bash.
run_update() {
  local npm_available="${1:-true}" fn="${2:-panel_update}" path="$TMP/npm-bin:$PATH"
  [[ "$npm_available" == true ]] || path="$TMP/git-only-bin"
  NPM_LOG="$NPM_LOG" INSTALL_DIR="$TMP/install" VENV_PATH="$TMP/no-venv" SYSTEMD_UNIT_DIR="$TMP/units" FN="$fn" TEST_PATH="$path" bash -c '
    set -euo pipefail
    source "$1/scripts/adminpanel-menu.sh"
    require_root() { :; }
    panel_uses_systemd() { return 0; }
    panel_backup() { :; }
    systemctl() { echo "systemctl $*"; }
    PATH="$TEST_PATH"
    eval "$FN"
    echo "changed=$PANEL_UPDATE_CHANGED"
  ' bash "$ROOT_DIR" </dev/null
}

fail() {
  echo "  FAIL $*" >&2
  exit 1
}

echo "[test] есть обновление и собранный интерфейс: npm ci, затем build:all в frontend/"
setup_repos
build_dist
new_upstream_commit
: >"$NPM_LOG"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ "$(cat "$NPM_LOG")" == "npm ci @ $TMP/install/frontend"$'\n'"npm run build:all @ $TMP/install/frontend" ]] \
  || fail "вызовы npm: $(cat "$NPM_LOG")"
grep -q "Перезапустите панель" "$TMP/out" || fail "нет подсказки про перезапуск"
grep -qx "changed=true" "$TMP/out" || fail "обновление кода не отмечено для вопроса о перезапуске"
echo "  OK"

echo "[test] интерфейс здесь не собирался (сервер только с агентом): npm не вызывается"
setup_repos
new_upstream_commit
: >"$NPM_LOG"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван без frontend/dist: $(cat "$NPM_LOG")"
run_update >"$TMP/out" 2>&1 || fail "повторное обновление завершилось ошибкой"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван без frontend/dist при актуальном репозитории: $(cat "$NPM_LOG")"
run_update true panel_restart >"$TMP/out" 2>&1 || fail "перезапуск завершился ошибкой"
! grep -q -- "--update" "$TMP/out" || fail "без frontend/dist предложена пересборка: $(cat "$TMP/out")"
echo "  OK"

echo "[test] репозиторий актуален, интерфейс собран после кода: npm не вызывается"
setup_repos
build_dist
mkdir -p "$TMP/install/frontend/node_modules/x"
touch -d '+1 min' "$TMP/install/frontend/node_modules/x/index.js" "$TMP/install/frontend/.eslintcache"
: >"$NPM_LOG"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой"
grep -qx "changed=false" "$TMP/out" || fail "без обновлений отмечено изменение: $(cat "$TMP/out")"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван без обновлений (файлы вне git не считаются): $(cat "$NPM_LOG")"
echo "  OK"

echo "[test] репозиторий актуален, но интерфейс собран до обновления кода (обновление меню 2.25.1): пересборка"
setup_repos
build_dist '-2 hours'
: >"$NPM_LOG"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ "$(cat "$NPM_LOG")" == "npm ci @ $TMP/install/frontend"$'\n'"npm run build:all @ $TMP/install/frontend" ]] \
  || fail "вызовы npm: $(cat "$NPM_LOG")"
grep -q "Перезапустите панель" "$TMP/out" || fail "нет подсказки про перезапуск"
grep -qx "changed=true" "$TMP/out" || fail "пересборка интерфейса не отмечена для вопроса о перезапуске"
rm -f "$TMP/install/frontend/dist/index.html"
: >"$NPM_LOG"
run_update >/dev/null 2>&1 || fail "обновление без index.html завершилось ошибкой"
[[ -s "$NPM_LOG" ]] || fail "нет index.html — интерфейс не пересобран"
echo "  OK"

echo "[test] интерфейс устарел, сборка не удалась: ошибка с командой для ручной пересборки"
setup_repos
build_dist '-2 hours'
set +e
NPM_FAIL_ON="run build:all" run_update >"$TMP/out" 2>&1
rc=$?
set -e
[[ "$rc" != 0 ]] || fail "сбой сборки не вернул ошибку"
grep -qF "cd $TMP/install/frontend && npm ci && npm run build:all" "$TMP/out" || fail "нет команды: $(cat "$TMP/out")"
! grep -q "Перезапустите панель" "$TMP/out" || fail "после сбоя предложен перезапуск"
echo "  OK"

echo "[test] после git pull шаги обновления выполняет уже обновлённый скрипт меню с диска"
setup_repos
build_dist
printf '#!/usr/bin/env bash\necho "new-menu $*" >>"$NPM_LOG"\nexit 7\n' >"$TMP/dev/scripts/adminpanel-menu.sh"
new_upstream_commit
: >"$NPM_LOG"
set +e
run_update >"$TMP/out" 2>&1
rc=$?
set -e
[[ "$(cat "$NPM_LOG")" == "new-menu --after-pull" ]] || fail "новый скрипт не запущен: $(cat "$NPM_LOG") $(cat "$TMP/out")"
[[ "$rc" == 7 ]] || fail "код возврата нового скрипта потерян: $rc"
echo "  OK"

echo "[test] --restart предупреждает, если интерфейс собран до обновления кода"
setup_repos
build_dist '-2 hours'
: >"$NPM_LOG"
run_update true panel_restart >"$TMP/out" 2>&1 || fail "перезапуск завершился ошибкой: $(cat "$TMP/out")"
grep -q -- "--update" "$TMP/out" || fail "нет предупреждения об устаревшем интерфейсе: $(cat "$TMP/out")"
grep -q "systemctl restart adminpanelaz" "$TMP/out" || fail "панель не перезапущена"
[[ ! -s "$NPM_LOG" ]] || fail "--restart сам запустил сборку"
build_dist
run_update true panel_restart >"$TMP/out" 2>&1 || fail "перезапуск завершился ошибкой"
! grep -q -- "--update" "$TMP/out" || fail "предупреждение при актуальном интерфейсе: $(cat "$TMP/out")"
echo "  OK"

echo "[test] сборка не удалась: ошибка с командой для ручной пересборки, без подсказки про перезапуск"
for step in "ci" "run build:all"; do
  setup_repos
  build_dist
  new_upstream_commit
  : >"$NPM_LOG"
  set +e
  NPM_FAIL_ON="$step" run_update >"$TMP/out" 2>&1
  rc=$?
  set -e
  [[ "$rc" != 0 ]] || fail "сбой npm $step не вернул ошибку"
  grep -qF "cd $TMP/install/frontend && npm ci && npm run build:all" "$TMP/out" \
    || fail "нет команды для ручной пересборки: $(cat "$TMP/out")"
  ! grep -q "Перезапустите панель" "$TMP/out" || fail "после сбоя предложен перезапуск"
done
echo "  OK"

echo "[test] сборка на сервере, а Node.js старый и не обновляется: код не меняется, npm не вызывается"
setup_repos
build_dist
new_upstream_commit
before="$(cat "$TMP/install/version")"
: >"$NPM_LOG"
set +e
NODE_FAKE_VERSION=v20.20.2 run_update >"$TMP/out" 2>&1
rc=$?
set -e
[[ "$rc" != 0 ]] || fail "обновление со старым Node.js прошло"
[[ "$(cat "$TMP/install/version")" == "$before" ]] || fail "код сменился до проверки Node.js"
! grep -q "^npm" "$NPM_LOG" || fail "npm вызван на старом Node.js"
grep -q "Обновление не начато" "$TMP/out" || fail "нет причины отказа: $(cat "$TMP/out")"
echo "  OK"

echo "[test] npm не установлен, а интерфейс собирался: ошибка"
setup_repos
build_dist
new_upstream_commit
set +e
run_update false >"$TMP/out" 2>&1
rc=$?
set -e
[[ "$rc" != 0 ]] || fail "без npm обновление прошло молча"
grep -q "npm" "$TMP/out" || fail "нет объяснения про npm: $(cat "$TMP/out")"
echo "  OK"

echo "[test] полное обновление (PANEL_UPDATE_CODE_ONLY=true): только git — без --after-pull и без пересборки"
setup_repos
build_dist
printf '#!/usr/bin/env bash\necho "new-menu $*" >>"$NPM_LOG"\nexit 7\n' >"$TMP/dev/scripts/adminpanel-menu.sh"
new_upstream_commit
: >"$NPM_LOG"
run_update true 'PANEL_UPDATE_CODE_ONLY=true; panel_update' >"$TMP/out" 2>&1 \
  || fail "обновление кода завершилось ошибкой: $(cat "$TMP/out")"
[[ ! -s "$NPM_LOG" ]] || fail "после git pull запущены шаги обновления: $(cat "$NPM_LOG")"
cmp -s "$TMP/install/version" "$TMP/dev/version" || fail "код не обновлён"
grep -qx "changed=true" "$TMP/out" || fail "обновление кода не отмечено"
setup_repos
build_dist '-2 hours'
: >"$NPM_LOG"
run_update true 'PANEL_UPDATE_CODE_ONLY=true; panel_update' >"$TMP/out" 2>&1 \
  || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ ! -s "$NPM_LOG" ]] || fail "устаревший интерфейс пересобран в шаге «Код»: $(cat "$NPM_LOG")"
grep -qx "changed=false" "$TMP/out" || fail "без обновлений отмечено изменение: $(cat "$TMP/out")"
echo "  OK"

# build_info [коммит] — метка сборки из CI в frontend/dist; по умолчанию коммит текущего HEAD установки.
build_info() {
  local commit="${1:-$(git -C "$TMP/install" rev-parse HEAD)}"
  printf '{"version":"test","commit":"%s"}\n' "$commit" >"$TMP/install/frontend/dist/.build-info.json"
}

echo "[test] интерфейс собран в CI для текущего коммита: npm не вызывается, даже если dist старее исходников"
setup_repos
build_dist '-2 hours'
build_info
: >"$NPM_LOG"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван при CI-сборке текущего коммита: $(cat "$NPM_LOG")"
run_update true panel_restart >"$TMP/out" 2>&1 || fail "перезапуск завершился ошибкой"
! grep -q -- "--update" "$TMP/out" || fail "CI-сборка считается устаревшей: $(cat "$TMP/out")"
echo "  OK"

echo "[test] интерфейс собран в CI для другого коммита: пересборка"
setup_repos
build_dist
build_info
new_upstream_commit
: >"$NPM_LOG"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ "$(cat "$NPM_LOG")" == "npm ci @ $TMP/install/frontend"$'\n'"npm run build:all @ $TMP/install/frontend" ]] \
  || fail "вызовы npm: $(cat "$NPM_LOG")"
echo "  OK"

echo "[test] PANEL_FRONTEND_SKIP_BUILD=1: сборка пропускается всегда (сервер без запаса RAM)"
setup_repos
build_dist '-2 hours'
new_upstream_commit
: >"$NPM_LOG"
PANEL_FRONTEND_SKIP_BUILD=1 run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван при PANEL_FRONTEND_SKIP_BUILD=1: $(cat "$NPM_LOG")"
grep -q "PANEL_FRONTEND_SKIP_BUILD=1" "$TMP/out" || fail "нет предупреждения о пропуске: $(cat "$TMP/out")"
echo "  OK"

echo "[test] npm нет, а CI-сборка для текущего коммита есть: обновление проходит без node"
setup_repos
build_dist
new_upstream_commit
build_info "$(git -C "$TMP/dev" rev-parse HEAD)"
: >"$NPM_LOG"
run_update false >"$TMP/out" 2>&1 || fail "без npm обновление не прошло при CI-сборке: $(cat "$TMP/out")"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван без npm в PATH: $(cat "$NPM_LOG")"
echo "  OK"

# channel_stub <код> — подменный panel-frontend-deploy.sh в установке: пишет вызов, при 0 «ставит» сборку.
channel_stub() {
  local code="$1"
  mkdir -p "$TMP/install/scripts"
  cat >"$TMP/install/scripts/panel-frontend-deploy.sh" <<EOF
#!/usr/bin/env bash
echo "deploy \$*" >>"$TMP/deploy.log"
[[ "$code" == 0 ]] || exit $code
commit=""
while [[ \$# -gt 0 ]]; do
  case "\$1" in
    --commit) commit="\$2"; shift 2 ;;
    *) shift ;;
  esac
done
mkdir -p "\$INSTALL_DIR/frontend/dist"
echo '<html>from-artifact</html>' >"\$INSTALL_DIR/frontend/dist/index.html"
printf '{"commit":"%s"}\n' "\$commit" >"\$INSTALL_DIR/frontend/dist/.build-info.json"
EOF
  chmod +x "$TMP/install/scripts/panel-frontend-deploy.sh"
}

echo "[test] готовый интерфейс из GitHub для нового коммита: npm не вызывается, dist ставится из артефакта"
setup_repos
build_dist '-2 hours'
new_upstream_commit
channel_stub 0
: >"$NPM_LOG"
: >"$TMP/deploy.log"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван при готовой сборке канала: $(cat "$NPM_LOG")"
grep -q -- "--commit $(git -C "$TMP/install" rev-parse HEAD)" "$TMP/deploy.log" \
  || fail "канал запрошен не для HEAD установки: $(cat "$TMP/deploy.log")"
grep -q -- "--no-restart" "$TMP/deploy.log" || fail "деплой перезапускал панель сам: $(cat "$TMP/deploy.log")"
grep -q "from-artifact" "$TMP/install/frontend/dist/index.html" || fail "dist не подменён готовой сборкой"
grep -q "поставлен из готовой сборки" "$TMP/out" || fail "нет сообщения об источнике: $(cat "$TMP/out")"
echo "  OK"

echo "[test] готовой сборки для коммита нет (код 3): интерфейс собирается на сервере"
setup_repos
build_dist '-2 hours'
new_upstream_commit
channel_stub 3
: >"$NPM_LOG"
run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
grep -q "Готовой сборки для" "$TMP/out" || fail "нет причины сборки на сервере: $(cat "$TMP/out")"
[[ "$(cat "$NPM_LOG")" == "npm ci @ $TMP/install/frontend"$'\n'"npm run build:all @ $TMP/install/frontend" ]] \
  || fail "вызовы npm: $(cat "$NPM_LOG")"
echo "  OK"

echo "[test] PANEL_FRONTEND_LOCAL_BUILD=1: канал не запрашивается, сборка на сервере"
setup_repos
build_dist '-2 hours'
new_upstream_commit
channel_stub 0
: >"$NPM_LOG"
: >"$TMP/deploy.log"
PANEL_FRONTEND_LOCAL_BUILD=1 run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ ! -s "$TMP/deploy.log" ]] || fail "канал запрошен при PANEL_FRONTEND_LOCAL_BUILD=1: $(cat "$TMP/deploy.log")"
[[ -s "$NPM_LOG" ]] || fail "при PANEL_FRONTEND_LOCAL_BUILD=1 нет сборки на сервере"
echo "  OK"

# fake_memory <MemTotal kB> <swap kB> — файлы /proc для проверки запаса RAM в тестах.
fake_memory() {
  printf 'MemTotal: %s kB\n' "$1" >"$TMP/meminfo"
  {
    printf 'Filename Type Size Used Priority\n'
    [[ "$2" == 0 ]] || printf '/swapfile file %s 0 -2\n' "$2"
  } >"$TMP/swaps"
}

echo "[test] нет сборки на GitHub и мало RAM: обновление не начинается, код не тронут"
setup_repos
build_dist
new_upstream_commit
fake_memory 900000 100000
before="$(cat "$TMP/install/version")"
: >"$NPM_LOG"
set +e
PANEL_FRONTEND_ARTIFACT_STATUS=missing PANEL_FRONTEND_MEMINFO="$TMP/meminfo" PANEL_FRONTEND_SWAPS="$TMP/swaps" \
  run_update >"$TMP/out" 2>&1
rc=$?
set -e
[[ "$rc" != 0 ]] || fail "обновление прошло без готовой сборки на малом RAM"
[[ "$(cat "$TMP/install/version")" == "$before" ]] || fail "код обновлён до проверки сборки"
[[ ! -s "$NPM_LOG" ]] || fail "npm вызван без согласия: $(cat "$NPM_LOG")"
grep -q "Обновление не начато" "$TMP/out" || fail "нет причины отказа: $(cat "$TMP/out")"
echo "  OK"

echo "[test] та же проверка + PANEL_FRONTEND_ALLOW_LOCAL_BUILD=1: собираем на сервере"
setup_repos
build_dist
new_upstream_commit
fake_memory 900000 100000
: >"$NPM_LOG"
PANEL_FRONTEND_ARTIFACT_STATUS=missing PANEL_FRONTEND_ALLOW_LOCAL_BUILD=1 \
  PANEL_FRONTEND_MEMINFO="$TMP/meminfo" PANEL_FRONTEND_SWAPS="$TMP/swaps" \
  run_update >"$TMP/out" 2>&1 || fail "обновление с разрешённой сборкой завершилось ошибкой: $(cat "$TMP/out")"
[[ -s "$NPM_LOG" ]] || fail "при разрешённой сборке npm не вызван"
cmp -s "$TMP/install/version" "$TMP/dev/version" || fail "код не обновлён"
echo "  OK"

echo "[test] сборки нет, но RAM хватает и нет TTY: собираем без вопроса"
setup_repos
build_dist
new_upstream_commit
fake_memory 8388608 0
: >"$NPM_LOG"
PANEL_FRONTEND_ARTIFACT_STATUS=missing PANEL_FRONTEND_MEMINFO="$TMP/meminfo" PANEL_FRONTEND_SWAPS="$TMP/swaps" \
  run_update >"$TMP/out" 2>&1 || fail "обновление завершилось ошибкой: $(cat "$TMP/out")"
[[ -s "$NPM_LOG" ]] || fail "npm не вызван при достаточном RAM"
cmp -s "$TMP/install/version" "$TMP/dev/version" || fail "код не обновлён"
echo "  OK"

echo "[test] origin не на GitHub (зеркало) и мало RAM: как раньше, собираем на сервере"
setup_repos
build_dist
new_upstream_commit
fake_memory 900000 100000
: >"$NPM_LOG"
PANEL_FRONTEND_MEMINFO="$TMP/meminfo" PANEL_FRONTEND_SWAPS="$TMP/swaps" \
  run_update >"$TMP/out" 2>&1 || fail "обновление из зеркала завершилось ошибкой: $(cat "$TMP/out")"
[[ -s "$NPM_LOG" ]] || fail "npm не вызван для зеркала"
echo "  OK"

echo "All menu update checks passed."
