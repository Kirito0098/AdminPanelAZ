#!/usr/bin/env bash
# «Новая установка» и --reinstall поверх рабочей панели не должны молча сбрасывать домен, HTTPS, портал и
# пароль: без явного выбора настройки остаются, а вопросы мастера задаются до удаления сервисов.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export CALLS="$TMP/calls"

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

FNS="$(for fn in env_get agent_env_value is_placeholder_secret panel_db_file installed_unit_env detect_installed_panel \
  panel_is_installed keep_panel_settings handle_existing_panel run_wizard_if_needed run_reinstall_action \
  seed_admin_user_from_env install_proxy_selected unit_file_installed reinstall_pending_file reinstall_roles \
  apply_reinstall_roles offer_unfinished_install; do
  sed -n "/^${fn}() {/,/^}/p" "$ROOT_DIR/install.sh"
done)"

mkdir -p "$TMP/root/.reinstall-backup" "$TMP/root/scripts" "$TMP/root/backend/data" "$TMP/units"
printf '#!/usr/bin/env bash\necho "uninstall $*" >>"$CALLS"\n' >"$TMP/root/scripts/uninstall.sh"
chmod +x "$TMP/root/scripts/uninstall.sh"
: >"$TMP/root/scripts/install-wizard.sh"

# run <код> [ПЕРЕМЕННАЯ=значение…] — функции install.sh; мастер, меню обновления и установка — заглушки
run() {
  local code="$1"
  shift
  : >"$CALLS"
  rc=0
  env SYSTEMD_UNIT_DIR="$TMP/units" "$@" bash -c '
    set -euo pipefail
    NON_INTERACTIVE="${NON_INTERACTIVE:-false}" ACCEPT_DEFAULTS="${ACCEPT_DEFAULTS:-false}" FORCE="${FORCE:-false}"
    NODE_ONLY=false PROXY_ONLY=false WITH_SYSTEMD=false WITH_NODE_AGENT=false WITH_PROXY_AGENT=false WIZARD_RAN=false
    REINSTALL_PREPARED=false PANEL_WAS_INSTALLED=false KEEP_PANEL_SETTINGS=false EXISTING_PANEL_HANDLED=false ENV_BACKUP_DIR=x
    source "$2/scripts/env-file.sh"
    ROOT_DIR="$3" BACKEND_DIR="$3/backend" ENV_FILE="$3/backend/.env"
    NODE_ENV_FILE="$3/backend/node_agent.env" PROXY_ENV_FILE="$3/backend/proxy_agent.env"
    log() { :; }
    print_warn() { :; }
    check_os() { :; }
    for fn in install_system_deps setup_backend setup_frontend; do
      eval "$fn() { echo $fn >>\"\$CALLS\"; [[ \"\${FAIL_AT:-}\" != $fn ]]; }"
    done
    die() { echo "DIE $*" >&2; exit 1; }
    for fn in resolve_project_dir ensure_executable_scripts ensure_backend_data_dirs; do eval "$fn() { :; }"; done
    install_controller_selected() { return 0; }
    wizard_install_proxy() { return 1; }
    wiz_env_exported() { return 1; }
    should_run_wizard() { [[ "$NON_INTERACTIVE" != true ]]; }
    run_install_wizard() { echo "wizard" >>"$CALLS"; WIZ_APPLY_CONFIRMED="${WIZARD_ANSWER:-true}"; }
    backup_env_for_reinstall() { echo "backup" >>"$CALLS"; }
    run_install_flow() {
      run_wizard_if_needed
      echo "install keep=$KEEP_PANEL_SETTINGS force=$FORCE node=$WITH_NODE_AGENT state=$WIZ_STATE_DIR" >>"$CALLS"
      rm -f "$(reinstall_pending_file)"
      if install_proxy_selected; then echo "proxy port=${WIZ_PROXY_AGENT_PORT:-}" >>"$CALLS"; fi
    }
    eval "$1"
    eval "$4"
  ' bash "$FNS" "$ROOT_DIR" "$TMP/root" "$code" </dev/null >"$TMP/out" 2>&1 || rc=$?
}
calls() { tr '\n' ';' <"$CALLS"; }

panel_present() {
  printf 'SECRET_KEY=existing-real-secret-0123456789abcdef\nDOMAIN=panel.example\nBACKEND_PORT=8123\n' >"$TMP/root/backend/.env"
  : >"$TMP/root/backend/data/adminpanel.db"
  printf 'Environment=ADMINPANELAZ_STATE_DIR=/srv/panel-state\n' >"$TMP/units/adminpanelaz.service"
}

echo "[test] -y поверх рабочей панели: мастер не запускается, настройки сохраняются"
panel_present
run 'run_install_flow' ACCEPT_DEFAULTS=true
[[ "$rc" -eq 0 && "$(calls)" == "install keep=true force=false node=false state=/srv/panel-state;" ]] \
  && ok "настройки сохранены" || bad "код $rc: $(calls) $(cat "$TMP/out")"

echo "[test] --reinstall -y: сайт nginx, firewall и системные настройки не удаляются, агент узла возвращается"
: >"$TMP/units/adminpanelaz-node.service"
run 'run_reinstall_action' ACCEPT_DEFAULTS=true
[[ "$rc" -eq 0 && "$(calls)" == "backup;install_system_deps;setup_backend;setup_frontend;uninstall "*";install keep=true force=false node=true state=/srv/panel-state;" ]] \
  && ok "порядок шагов" || bad "код $rc: $(calls) $(cat "$TMP/out")"
! grep -qE -- '--remove-(nginx|firewall|system-config)' "$CALLS" && ok "публикация не снимается" || bad "$(calls)"
rm -f "$TMP/units/adminpanelaz-node.service"

echo "[test] --reinstall возвращает прокси-агента с этого же сервера, со сбросом настроек и без"
: >"$TMP/units/adminpanelaz-proxy.service"
printf 'PROXY_AGENT_PORT=9777\n' >"$TMP/root/backend/proxy_agent.env"
for force in false true; do
  run 'run_reinstall_action' ACCEPT_DEFAULTS=true FORCE="$force"
  [[ "$rc" -eq 0 && "$(calls)" == *"uninstall "*";install "*";proxy port=9777;" ]] \
    && ok "прокси возвращён, force=$force" || bad "код $rc: $(calls) $(cat "$TMP/out")"
done
rm -f "$TMP/units/adminpanelaz-proxy.service" "$TMP/root/backend/proxy_agent.env"

echo "[test] переустановка со сбросом: мастер до удаления, отказ в мастере оставляет панель"
run 'run_reinstall_action' ACCEPT_DEFAULTS=true FORCE=true
[[ "$rc" -eq 0 && "$(calls)" == "backup;wizard;install_system_deps;setup_backend;setup_frontend;uninstall "*"--remove-nginx"*";install keep=false force=true"* ]] \
  && ok "мастер раньше удаления" || bad "код $rc: $(calls) $(cat "$TMP/out")"
run 'run_reinstall_action' ACCEPT_DEFAULTS=true FORCE=true WIZARD_ANSWER=false
[[ "$rc" -eq 0 && "$(calls)" == "backup;wizard;" ]] && ok "отказ: ничего не удалено" || bad "код $rc: $(calls)"

echo "[test] нет сети: переустановка останавливается до удаления сервисов"
run 'run_reinstall_action' ACCEPT_DEFAULTS=true FAIL_AT=setup_backend
[[ "$rc" -ne 0 && "$(calls)" == "backup;install_system_deps;setup_backend;" ]] && ok "сервисы не тронуты" || bad "код $rc: $(calls)"

echo "[test] --reinstall --non-interactive ставит то же, что было, вместе со службами"
ROLES='run_install_flow() { echo "node_only=$NODE_ONLY proxy_only=$PROXY_ONLY node=$WITH_NODE_AGENT proxy=$WITH_PROXY_AGENT systemd=$WITH_SYSTEMD" >>"$CALLS"; }; run_reinstall_action'
: >"$TMP/units/adminpanelaz-node.service"
for force in false true; do
  run "$ROLES" NON_INTERACTIVE=true FORCE="$force"
  [[ "$rc" -eq 0 && "$(calls)" == *"node_only=false proxy_only=false node=true proxy=false systemd=true;" ]] \
    && ok "панель с узлом, force=$force" || bad "код $rc: $(calls) $(cat "$TMP/out")"
done
echo "[test] переустановка оборвалась после удаления: повтор помнит роли, хотя служб уже нет"
rm -f "$TMP/units/"*
run "$ROLES" NON_INTERACTIVE=true
[[ "$rc" -eq 0 && "$(calls)" == *"node_only=false proxy_only=false node=true proxy=false systemd=true;" ]] \
  && ok "роли из файла" || bad "код $rc: $(calls) $(cat "$TMP/out")"
rm -f "$TMP/root/.reinstall-backup/unfinished-roles"
mv "$TMP/root/backend/.env" "$TMP/env.saved"
: >"$TMP/units/adminpanelaz-node.service"
run "$ROLES" NON_INTERACTIVE=true
[[ "$rc" -eq 0 && "$(calls)" == *"node_only=true proxy_only=false node=false proxy=false systemd=true;" ]] \
  && ok "сервер-узел остаётся узлом" || bad "код $rc: $(calls) $(cat "$TMP/out")"
rm -f "$TMP/units/"* "$TMP/root/.reinstall-backup/unfinished-roles"
mv "$TMP/env.saved" "$TMP/root/backend/.env"

echo "[test] данные есть, службы нет: вместо «обновить» — продолжить установку с мастером"
run 'ui_info_box() { :; }
  read() { choice="$ANSWER"; }
  offer_unfinished_install; echo "keep=$KEEP_PANEL_SETTINGS" >>"$CALLS"' ANSWER=1
[[ "$rc" -eq 0 && "$(calls)" == "backup;keep=false;" ]] && ok "мастер, .env сохранён в копии" || bad "код $rc: $(calls) $(cat "$TMP/out")"
panel_present

echo "[test] пароль администратора работающей панели не перезаписывается из .env"
run 'NON_INTERACTIVE=true PANEL_WAS_INSTALLED=true VENV_DIR=/nonexistent; seed_admin_user_from_env; echo done >>"$CALLS"'
[[ "$rc" -eq 0 && "$(calls)" == "done;" ]] && ok "учётная запись не тронута" || bad "код $rc: $(cat "$TMP/out")"

echo "[test] чистый сервер: обычный мастер"
rm -f "$TMP/root/backend/.env" "$TMP/root/backend/data/adminpanel.db" "$TMP/units/adminpanelaz.service"
run 'run_install_flow' ACCEPT_DEFAULTS=true
[[ "$rc" -eq 0 && "$(calls)" == "wizard;install keep=false force=true node=false state=;" ]] \
  && ok "мастер запущен" || bad "код $rc: $(calls) $(cat "$TMP/out")"

echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
