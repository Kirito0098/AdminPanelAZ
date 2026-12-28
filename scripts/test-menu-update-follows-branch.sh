#!/usr/bin/env bash
# Обновление из консольного меню следует тем же правилам ветки, что и обновление из панели (node_update.py):
# ветка обновляется из своего upstream, `main` без upstream — из origin/main, detached HEAD и ветка без upstream
# не обновляются, сброс после переписанной истории — только на upstream той же ветки и только если все
# локальные коммиты уже есть на сервере git.
# shellcheck disable=SC2016
set -euo pipefail

export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
AFTER_LOG="$TMP/after-pull.log"
RELEASE="release/9.9.9"
UNPUSHED="В локальной ветке есть коммиты, которых нет на сервере git"

git_q() { git -c init.defaultBranch=main "$@" >/dev/null 2>&1; }
rev() { git -C "$1" rev-parse "$2"; }
git_identity() { git -C "$1" config user.email t@t && git -C "$1" config user.name t; }

# Репозиторий «origin» с main и веткой релиза, рабочая копия разработчика и установка.
# Меню в репозитории — заглушка: отмечает, что шаги после обновления кода запущены.
setup_repos() {
  rm -rf "${TMP:?}/origin.git" "${TMP:?}/install" "${TMP:?}/dev"
  git_q init --bare "$TMP/origin.git"
  git_q clone "$TMP/origin.git" "$TMP/dev"
  git_identity "$TMP/dev"
  mkdir -p "$TMP/dev/scripts"
  printf '#!/usr/bin/env bash\necho "after $*" >>"$AFTER_LOG"\n' >"$TMP/dev/scripts/adminpanel-menu.sh"
  # Как в 2.26.5: эти файлы лежат в git с режимом 100644 (install.sh делает их +x в рабочей копии).
  local f
  for f in console-command.sh lib-agent-key.sh update-preview.sh test-nginx-repair-health-check.sh; do
    printf '#!/usr/bin/env bash\ntrue\n' >"$TMP/dev/scripts/$f"
  done
  echo base >"$TMP/dev/version"
  echo .runtime/ >"$TMP/dev/.gitignore"
  git_q -C "$TMP/dev" add -A
  git_q -C "$TMP/dev" commit -m base
  git_q -C "$TMP/dev" push origin HEAD:main
  git_q -C "$TMP/dev" push origin "HEAD:refs/heads/$RELEASE"
  git_q clone "$TMP/origin.git" "$TMP/install"
  git_identity "$TMP/install"
  : >"$AFTER_LOG"
}

# local_commit — коммит в установке, которого нет на origin
local_commit() {
  echo "local $RANDOM" >"$TMP/install/local"
  git_q -C "$TMP/install" add local
  git_q -C "$TMP/install" commit -m local
}

# upstream_commit <ветка> — новый коммит в ветку на origin
upstream_commit() {
  git_q -C "$TMP/dev" fetch origin
  git_q -C "$TMP/dev" checkout -B "$1" "origin/$1"
  echo "$1 $RANDOM" >"$TMP/dev/version"
  git_q -C "$TMP/dev" commit -am "next $1"
  git_q -C "$TMP/dev" push origin "HEAD:refs/heads/$1"
}

checkout_release() {
  git_q -C "$TMP/install" fetch origin
  git_q -C "$TMP/install" checkout -b "$RELEASE" --track "origin/$RELEASE"
}

# run_update [аргумент меню] — panel_update, с аргументом — main "$@" (как `adminpanel-menu.sh --update`).
# GIT_STATUS_FAILS=1 — `git status` завершается ошибкой.
run_update() {
  AFTER_LOG="$AFTER_LOG" INSTALL_DIR="$TMP/install" VENV_PATH="${TEST_VENV:-$TMP/no-venv}" SYSTEMD_UNIT_DIR="$TMP/units" \
    GIT_STATUS_FAILS="${GIT_STATUS_FAILS:-}" \
    ADMINPANELAZ_REQUIRE_SIGNED_COMMITS="${ADMINPANELAZ_REQUIRE_SIGNED_COMMITS:-}" bash -c '
    set -euo pipefail
    source "$1/scripts/adminpanel-menu.sh"
    shift
    require_root() { :; }
    menu_ensure_root() { :; }
    if [[ -n "$GIT_STATUS_FAILS" ]]; then
      git() { if [[ " $* " == *" status "* ]]; then return 128; fi; command git "$@"; }
    fi
    if [[ $# -gt 0 ]]; then main "$@"; else panel_update; fi
  ' bash "$ROOT_DIR" "$@"
}

# run_update_rc [аргумент меню] — запуск с сохранением кода возврата в $rc и вывода в $TMP/out
run_update_rc() {
  set +e
  run_update "$@" >"$TMP/out" 2>&1
  rc=$?
  set -e
}

fail() {
  echo "  FAIL $*" >&2
  [[ -f "$TMP/out" ]] && sed 's/^/    | /' "$TMP/out" >&2
  exit 1
}

is_ancestor() { git -C "$TMP/install" merge-base --is-ancestor "$1" "$2"; }
# diverged_from_origin <коммит> — HEAD установки не предок коммита (в origin есть обе истории)
diverged_from_origin() {
  local head
  head="$(rev "$TMP/install" HEAD)"
  git -C "$TMP/origin.git" cat-file -e "$head^{commit}" && \
    ! git -C "$TMP/origin.git" merge-base --is-ancestor "$head" "$1"
}

echo "[test] ветка релиза с upstream: fast-forward из своего upstream, коммиты main не приходят"
setup_repos
checkout_release
upstream_commit main
upstream_commit "$RELEASE"
main_tip="$(rev "$TMP/origin.git" main)"
release_tip="$(rev "$TMP/origin.git" "$RELEASE")"
run_update_rc
[[ "$rc" == 0 ]] || fail "обновление завершилось ошибкой ($rc)"
[[ "$(git -C "$TMP/install" branch --show-current)" == "$RELEASE" ]] || fail "ветка сменилась"
[[ "$(rev "$TMP/install" HEAD)" == "$release_tip" ]] || fail "ветка не на вершине своего upstream"
! is_ancestor "$main_tip" HEAD || fail "в ветку релиза попал коммит main"
grep -q "Код обновлён" "$TMP/out" || fail "нет сообщения «Код обновлён»"
[[ "$(cat "$AFTER_LOG")" == "after --after-pull" ]] || fail "шаги после обновления не запущены: $(cat "$AFTER_LOG")"
echo "  OK"

echo "[test] ветка релиза актуальна, в main новый коммит: «актуален», ничего не меняется"
setup_repos
checkout_release
upstream_commit main
before="$(rev "$TMP/install" HEAD)"
run_update_rc
[[ "$rc" == 0 ]] || fail "обновление завершилось ошибкой ($rc)"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD изменился"
grep -q "Репозиторий актуален" "$TMP/out" || fail "нет сообщения «Репозиторий актуален»"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены без обновления"
echo "  OK"

echo "[test] main без upstream обновляется с origin/main"
setup_repos
git_q -C "$TMP/install" branch --unset-upstream main
upstream_commit main
upstream_commit "$RELEASE"
run_update_rc
[[ "$rc" == 0 ]] || fail "обновление завершилось ошибкой ($rc)"
[[ "$(git -C "$TMP/install" branch --show-current)" == main ]] || fail "ветка сменилась"
[[ "$(rev "$TMP/install" HEAD)" == "$(rev "$TMP/origin.git" main)" ]] || fail "main не на вершине origin/main"
echo "  OK"

echo "[test] --update на main: код возврата 0 после обновления, ненулевой при отказе"
setup_repos
upstream_commit main
run_update_rc --update
[[ "$rc" == 0 ]] || fail "--update завершился ошибкой ($rc)"
[[ "$(rev "$TMP/install" HEAD)" == "$(rev "$TMP/origin.git" main)" ]] || fail "main не на вершине origin/main"
[[ "$(cat "$AFTER_LOG")" == "after --after-pull" ]] || fail "шаги после обновления не запущены"
local_commit
upstream_commit main
run_update_rc --update
[[ "$rc" != 0 ]] || fail "--update с неотправленным коммитом при расхождении завершился без ошибки"
grep -qF "$UNPUSHED" "$TMP/out" || fail "нет объяснения про коммиты, которых нет на сервере"
echo "  OK"

echo "[test] только локальные коммиты (без отставания): «актуален», коммиты на месте"
setup_repos
checkout_release
local_commit
before="$(rev "$TMP/install" HEAD)"
run_update_rc
[[ "$rc" == 0 ]] || fail "обновление завершилось ошибкой ($rc)"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD изменился"
grep -q "Репозиторий актуален" "$TMP/out" || fail "нет сообщения «Репозиторий актуален»"
grep -qF "Локальных коммитов, которых нет в origin/$RELEASE: 1" "$TMP/out" || fail "нет сообщения о локальных коммитах"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены без обновления"
echo "  OK"

echo "[test] detached HEAD: отказ с объяснением, рабочая копия не меняется"
setup_repos
git_q -C "$TMP/install" checkout --detach
upstream_commit main
upstream_commit "$RELEASE"
before="$(rev "$TMP/install" HEAD)"
run_update_rc
[[ "$rc" != 0 ]] || fail "обновление в detached HEAD прошло без ошибки"
grep -q "detached HEAD" "$TMP/out" || fail "нет объяснения про detached HEAD"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD изменился"
! git -C "$TMP/install" symbolic-ref -q HEAD >/dev/null || fail "рабочая копия переключена на ветку"
[[ -z "$(git -C "$TMP/install" status --porcelain)" ]] || fail "рабочая копия изменена"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены"
echo "  OK"

echo "[test] ветка без upstream: отказ с подсказкой git branch -u, рабочая копия не меняется"
setup_repos
git_q -C "$TMP/install" checkout -b feature
upstream_commit main
before="$(rev "$TMP/install" HEAD)"
run_update_rc
[[ "$rc" != 0 ]] || fail "обновление ветки без upstream прошло без ошибки"
grep -q "У ветки feature нет upstream" "$TMP/out" || fail "нет объяснения про upstream"
grep -qF "git branch -u origin/feature" "$TMP/out" || fail "нет подсказки git branch -u"
[[ "$(git -C "$TMP/install" branch --show-current)" == feature ]] || fail "ветка сменилась"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD изменился"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены"
echo "  OK"

# rewrite_release — на origin история ветки релиза переписана (force-push), в main тоже новый коммит
rewrite_release() {
  git_q -C "$TMP/dev" fetch origin
  git_q -C "$TMP/dev" checkout -B "$RELEASE" "origin/$RELEASE"
  git_q -C "$TMP/dev" reset --hard HEAD~1
  echo "rewritten $RANDOM" >"$TMP/dev/version"
  git_q -C "$TMP/dev" commit -am rewritten
  git_q -C "$TMP/dev" push -f origin "HEAD:refs/heads/$RELEASE"
  upstream_commit main
}

echo "[test] переписанная история, чистое дерево: reset --hard на upstream той же ветки, не на main"
setup_repos
upstream_commit "$RELEASE"
checkout_release
rewrite_release
release_tip="$(rev "$TMP/origin.git" "$RELEASE")"
main_tip="$(rev "$TMP/origin.git" main)"
diverged_from_origin "$release_tip" || fail "история не расходится — проверка сброса ничего не проверяет"
run_update_rc
[[ "$rc" == 0 ]] || fail "обновление завершилось ошибкой ($rc)"
[[ "$(git -C "$TMP/install" branch --show-current)" == "$RELEASE" ]] || fail "ветка сменилась"
[[ "$(rev "$TMP/install" HEAD)" == "$release_tip" ]] || fail "ветка не сброшена на свой upstream"
! is_ancestor "$main_tip" HEAD || fail "ветка релиза сброшена на main"
grep -qF "История переписана: reset --hard origin/$RELEASE" "$TMP/out" || fail "нет сообщения о сбросе"
[[ "$(cat "$AFTER_LOG")" == "after --after-pull" ]] || fail "шаги после обновления не запущены"
echo "  OK"

echo "[test] переписанная история, локальные изменения: отказ, ничего не сбрасывается"
setup_repos
upstream_commit "$RELEASE"
checkout_release
rewrite_release
before="$(rev "$TMP/install" HEAD)"
diverged_from_origin "$(rev "$TMP/origin.git" "$RELEASE")" || fail "история не расходится"
echo local-edit >>"$TMP/install/version"
run_update_rc
[[ "$rc" != 0 ]] || fail "обновление с локальными изменениями прошло без ошибки"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD изменился"
grep -q local-edit "$TMP/install/version" || fail "локальные изменения потеряны"
! grep -q "Код обновлён" "$TMP/out" || fail "сообщено «Код обновлён»"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены"
echo "  OK"

echo "[test] расхождение с неотправленным локальным коммитом, чистое дерево: отказ, коммит сохранён"
setup_repos
checkout_release
local_commit
upstream_commit "$RELEASE"
before="$(rev "$TMP/install" HEAD)"
run_update_rc
[[ "$rc" != 0 ]] || fail "обновление с неотправленным коммитом прошло без ошибки"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "локальный коммит потерян"
grep -qF "$UNPUSHED" "$TMP/out" || fail "нет объяснения про коммиты, которых нет на сервере"
! grep -q "Код обновлён" "$TMP/out" || fail "сообщено «Код обновлён»"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены"
echo "  OK"

echo "[test] переписанная история и неотправленный коммит поверх неё: отказ, коммит сохранён"
setup_repos
upstream_commit "$RELEASE"
checkout_release
local_commit
rewrite_release
before="$(rev "$TMP/install" HEAD)"
run_update_rc
[[ "$rc" != 0 ]] || fail "обновление с неотправленным коммитом прошло без ошибки"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "локальный коммит потерян"
grep -qF "$UNPUSHED" "$TMP/out" || fail "нет объяснения про коммиты, которых нет на сервере"
echo "  OK"

echo "[test] переписанная история, локальные коммиты есть в другой ветке origin: reset --hard"
setup_repos
upstream_commit "$RELEASE"
checkout_release
git_q -C "$TMP/dev" push origin "origin/$RELEASE:refs/heads/backup"
rewrite_release
release_tip="$(rev "$TMP/origin.git" "$RELEASE")"
run_update_rc
[[ "$rc" == 0 ]] || fail "обновление завершилось ошибкой ($rc)"
[[ "$(rev "$TMP/install" HEAD)" == "$release_tip" ]] || fail "ветка не сброшена на свой upstream"
echo "  OK"

echo "[test] git status завершился ошибкой: дерево считается изменённым, сброса нет"
setup_repos
upstream_commit "$RELEASE"
checkout_release
rewrite_release
before="$(rev "$TMP/install" HEAD)"
GIT_STATUS_FAILS=1 run_update_rc
[[ "$rc" != 0 ]] || fail "обновление при сбое git status прошло без ошибки"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD сброшен при сбое git status"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены"
echo "  OK"

echo "[test] интерактивное меню: отказ обновления не закрывает меню"
setup_repos
git_q -C "$TMP/install" checkout --detach
set +e
AFTER_LOG="$AFTER_LOG" INSTALL_DIR="$TMP/install" VENV_PATH="$TMP/no-venv" SYSTEMD_UNIT_DIR="$TMP/units" bash -c '
  set -euo pipefail
  source "$1/scripts/adminpanel-menu.sh"
  require_root() { :; }
  menu_action panel_update
  echo "menu alive"
' bash "$ROOT_DIR" </dev/null >"$TMP/out" 2>&1
rc=$?
set -e
[[ "$rc" == 0 ]] || fail "меню завершилось после отказа ($rc)"
grep -q "detached HEAD" "$TMP/out" || fail "нет объяснения отказа"
grep -q "menu alive" "$TMP/out" || fail "меню не продолжило работу"
echo "  OK"

echo "[test] 2.26.5: chmod +x файлов, которые в git 644, не мешает fast-forward"
setup_repos
exec_files=(scripts/console-command.sh scripts/lib-agent-key.sh scripts/update-preview.sh scripts/test-nginx-repair-health-check.sh)
for f in "${exec_files[@]}"; do
  chmod +x "$TMP/install/$f"
done
git_q -C "$TMP/dev" update-index --chmod=+x "${exec_files[@]}"
git_q -C "$TMP/dev" commit -m "make scripts executable"
git_q -C "$TMP/dev" push origin HEAD:main
run_update_rc --update
[[ "$rc" == 0 ]] || fail "обновление с chmod-изменениями завершилось ошибкой ($rc)"
[[ "$(rev "$TMP/install" HEAD)" == "$(rev "$TMP/origin.git" main)" ]] || fail "main не на вершине origin/main"
[[ "$(cat "$AFTER_LOG")" == "after --after-pull" ]] || fail "шаги после обновления не запущены"
for f in "${exec_files[@]}"; do
  [[ "$(git -C "$TMP/install" ls-files -s "$f" | awk '{print $1}')" == 100755 ]] || fail "$f: в индексе не 100755"
  [[ -x "$TMP/install/$f" ]] || fail "$f: файл не исполняемый"
done
echo "  OK"

echo "[test] 2.26.5: chmod вместе с реальной правкой содержимого — отказ, правка сохранена"
setup_repos
edit_file=scripts/lib-agent-key.sh
chmod +x "$TMP/install/$edit_file"
echo "local edit" >>"$TMP/install/$edit_file"
git_q -C "$TMP/dev" update-index --chmod=+x "$edit_file"
git_q -C "$TMP/dev" commit -m "make script executable"
git_q -C "$TMP/dev" push origin HEAD:main
before="$(rev "$TMP/install" HEAD)"
run_update_rc --update
[[ "$rc" != 0 ]] || fail "обновление с локальной правкой содержимого прошло без ошибки"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD изменился"
grep -q "local edit" "$TMP/install/$edit_file" || fail "локальная правка потеряна"
grep -qF "локальные изменения" "$TMP/out" || fail "нет объяснения про локальные изменения"
echo "  OK"

echo "[test] обновление выводит полный SHA нового коммита"
setup_repos
upstream_commit main
tip="$(rev "$TMP/origin.git" main)"
run_update_rc
[[ "$rc" == 0 ]] || fail "обновление завершилось ошибкой ($rc)"
grep -qF "$tip" "$TMP/out" || fail "полный SHA не напечатан: $(cat "$TMP/out")"
echo "  OK"

echo "[test] ADMINPANELAZ_REQUIRE_SIGNED_COMMITS=1: неподписанный коммит не ставится"
setup_repos
upstream_commit main
before="$(rev "$TMP/install" HEAD)"
ADMINPANELAZ_REQUIRE_SIGNED_COMMITS=1 run_update_rc
[[ "$rc" != 0 ]] || fail "неподписанный коммит установлен без ошибки"
grep -q "подпис" "$TMP/out" || fail "нет объяснения про подпись: $(cat "$TMP/out")"
[[ "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "HEAD изменился"
[[ ! -s "$AFTER_LOG" ]] || fail "шаги после обновления запущены"
echo "  OK"

echo "[test] обновление оборвалось после смены кода: повтор доделывает его, а не отвечает «актуален»"
setup_repos
before="$(rev "$TMP/install" HEAD)"
upstream_commit main
run_update_rc
[[ -f "$TMP/install/.runtime/update-pending" ]] || fail "нет метки незаконченного обновления"
: >"$AFTER_LOG"
run_update_rc
[[ "$rc" == 0 && "$(cat "$AFTER_LOG")" == "after --after-pull" ]] || fail "незаконченное обновление не продолжено ($rc)"
[[ "$(cat "$TMP/install/.git/adminpanelaz-previous")" == "$before" ]] || fail "прежний коммит не запомнен"
echo "  OK"

# upstream_changes_files — в main файл version изменён, console-command.sh удалён, added добавлен
upstream_changes_files() {
  upstream_commit main
  git_q -C "$TMP/dev" rm scripts/console-command.sh
  echo new >"$TMP/dev/added"
  git_q -C "$TMP/dev" add -A
  git_q -C "$TMP/dev" commit -m more
  git_q -C "$TMP/dev" push origin HEAD:main
}
# break_switch — процесс убит посреди git merge: HEAD прежний, часть файлов уже новая
break_switch() {
  git_q -C "$TMP/install" fetch origin
  rev "$TMP/install" origin/main >"$TMP/install/.git/adminpanelaz-switching"
  echo half >"$TMP/install/version"
  echo ne >"$TMP/install/added"
  rm -f "$TMP/install/scripts/console-command.sh"
}

echo "[test] смена кода оборвалась на середине: файлы обновления возвращаются, правка человека остаётся"
setup_repos
upstream_changes_files
break_switch
run_update_rc
[[ "$rc" == 0 && "$(rev "$TMP/install" HEAD)" == "$(rev "$TMP/origin.git" main)" ]] || fail "обновление не продолжилось ($rc)"
[[ -z "$(git -C "$TMP/install" status --porcelain)" ]] || fail "остались файлы двух версий"
[[ ! -e "$TMP/install/.git/adminpanelaz-switching" ]] || fail "метка смены кода не снята"
setup_repos
upstream_changes_files
break_switch
echo mine >>"$TMP/install/scripts/lib-agent-key.sh"
run_update_rc
grep -q mine "$TMP/install/scripts/lib-agent-key.sh" || fail "правка человека потеряна"
echo "  OK"

echo "[test] pip новой версии не прошёл: код прежний; второе обновление одновременно не запускается"
setup_repos
mkdir -p "$TMP/dev/backend" "$TMP/venv/bin"
echo "newpkg==1" >"$TMP/dev/backend/requirements.txt"
git_q -C "$TMP/dev" add -A
git_q -C "$TMP/dev" commit -m deps
git_q -C "$TMP/dev" push origin HEAD:main
printf '#!/usr/bin/env bash\necho 3.12.3\n' >"$TMP/venv/bin/python"
printf '#!/usr/bin/env bash\ncat "${@: -1}"; exit 1\n' >"$TMP/venv/bin/pip"
chmod +x "$TMP/venv/bin/python" "$TMP/venv/bin/pip"
before="$(rev "$TMP/install" HEAD)"
TEST_VENV="$TMP/venv" run_update_rc
[[ "$rc" != 0 && "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "код сменился при ошибке pip ($rc)"
grep -q "newpkg==1" "$TMP/out" || fail "ставились не зависимости новой версии"
[[ ! -e "$TMP/install/.runtime/update-pending" ]] || fail "обновление отмечено начатым"
exec 7>"$TMP/install/.git/adminpanelaz-update.lock"
flock 7
run_update_rc
exec 7>&-
[[ "$rc" != 0 && "$(rev "$TMP/install" HEAD)" == "$before" ]] || fail "второе обновление не остановлено"
echo "  OK"

echo "All menu branch update checks passed."
