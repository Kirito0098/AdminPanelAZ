#!/usr/bin/env bash
# ==============================================================================
# AdminPanelAZ — установщик веб-панели управления AntiZapret VPN
# Поддерживаемые ОС: Ubuntu 24.04–26.04 / Debian 13 (как у AntiZapret-VPN)
#
# Быстрый старт:
#   sudo ./install.sh           # интерактивное меню с подсказками
#   sudo ./install.sh --help    # полный список опций и примеры
#
# Основные режимы:
#   (по умолчанию)      установка панели управления (controller)
#   --node-only         только агент узла для VPN-сервера
#   --proxy-only        только proxy_agent для RU-прокси (без панели и без proxy.sh)
#   --with-systemd      автозапуск как системный сервис
#   --reinstall         переустановка с сохранением backend/.env
#   --update            полное обновление: код + конфигурация сервера (без мастера)
#   --uninstall         удаление сервисов (каталог проекта остаётся)
#   --purge-all         удаление без следов
# ==============================================================================
set -euo pipefail

DEFAULT_INSTALL_GIT="https://github.com/Kirito0098/AdminPanelAZ.git"
DEFAULT_INSTALL_TARGET="/opt/AdminPanelAZ"

_script_path="${BASH_SOURCE[0]:-}"
if [[ -n "$_script_path" && "$_script_path" != bash && "$_script_path" != -bash ]]; then
  _script_dir="$(cd "$(dirname "$_script_path")" && pwd)"
else
  _script_dir=""
fi

# Имена переменных установщика для sudo: -E в sudo-rs (Ubuntu 25.10+) может не действовать, а значения
# в аргументах (sudo env ИМЯ=…) попали бы в журнал вместе с паролями.
sudo_env_names() {
  compgen -e | grep -E '^(WIZ_|INSTALL_|ADMINPANELAZ_|PANEL_FRONTEND_|NODE_AGENT_|PROXY_AGENT_|https?_proxy$|HTTPS?_PROXY$|no_proxy$|NO_PROXY$|NO_COLOR$|LANG$|LC_ALL$|TERM$)' \
    | paste -sd, -
}

bootstrap_remote_install() {
  if [[ -n "$_script_dir" && -f "$_script_dir/scripts/install-ui.sh" && -f "$_script_dir/scripts/install-wizard.sh" && -f "$_script_dir/scripts/uninstall.sh" && -f "$_script_dir/backend/requirements.txt" && -f "$_script_dir/systemd/adminpanelaz.service" && -f "$_script_dir/backend/.env.example" ]]; then
    return 0
  fi

  local git_url="${INSTALL_FROM_GIT:-$DEFAULT_INSTALL_GIT}"
  local target="${INSTALL_TARGET:-$DEFAULT_INSTALL_TARGET}"

  echo "[install] Загрузка AdminPanelAZ из $git_url в $target ..."

  if ! command -v git >/dev/null 2>&1; then
    if [[ "$(id -u)" -eq 0 ]] && command -v apt-get >/dev/null 2>&1; then
      echo "[install] git не найден — установка через apt..."
      export DEBIAN_FRONTEND=noninteractive
      # Репозитория ещё нет, общей ap_apt_get тоже: занятый списками пакетов apt ждём до минуты.
      for _ in {1..12}; do
        apt-get update -qq && break
        sleep 5
      done
      apt-get install -y git -o DPkg::Lock::Timeout=300
    fi
  fi
  if ! command -v git >/dev/null 2>&1; then
    echo "[install] ОШИБКА: git не найден. Установите: apt install -y git" >&2
    exit 1
  fi

  if [[ "$(id -u)" -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
      echo "[install] Перезапуск с sudo для клонирования в $target ..."
      # $0 ненадёжен при curl|bash / bash -s — клонируем через sudo и запускаем install.sh из каталога
      exec sudo "--preserve-env=$(sudo_env_names)" env INSTALL_FROM_GIT="$git_url" INSTALL_TARGET="$target" bash -s "$@" <<'BOOTSTRAP'
set -euo pipefail
git_url="${INSTALL_FROM_GIT}"
target="${INSTALL_TARGET}"
mkdir -p "$(dirname "$target")"
if [[ -d "$target/.git" ]]; then
  git -C "$target" -c core.fileMode=false pull --ff-only || true
elif [[ -d "$target" ]]; then
  echo "[install] ОШИБКА: $target существует, но это не git-репозиторий AdminPanelAZ" >&2
  exit 1
else
  git clone "$git_url" "$target"
fi
exec bash "$target/install.sh" "$@"
BOOTSTRAP
    fi
    echo "[install] ОШИБКА: для установки в $target нужны права root (sudo)." >&2
    exit 1
  fi

  mkdir -p "$(dirname "$target")"
  if [[ -d "$target/.git" ]]; then
    echo "[install] Репозиторий уже существует, обновление (git pull)..."
    git -C "$target" -c core.fileMode=false pull --ff-only || echo "[install] ВНИМАНИЕ: git pull не удался, используем существующую копию" >&2
  elif [[ -d "$target" ]]; then
    echo "[install] ОШИБКА: $target существует, но это не git-репозиторий AdminPanelAZ" >&2
    exit 1
  else
    git clone "$git_url" "$target"
  fi

  exec bash "$target/install.sh" "$@"
}

bootstrap_remote_install "$@"

ROOT_DIR="${_script_dir:-$(pwd)}"
# shellcheck source=scripts/install-ui.sh
source "$ROOT_DIR/scripts/install-ui.sh"
# shellcheck source=scripts/python-runtime.sh
source "$ROOT_DIR/scripts/python-runtime.sh"
# shellcheck source=scripts/system-packages.sh
source "$ROOT_DIR/scripts/system-packages.sh"
ui_init
# shellcheck source=scripts/node-runtime.sh
source "$ROOT_DIR/scripts/node-runtime.sh"
# shellcheck source=scripts/install-port-check.sh
source "$ROOT_DIR/scripts/install-port-check.sh"
# shellcheck source=scripts/install-reboot-check.sh
source "$ROOT_DIR/scripts/install-reboot-check.sh"
# shellcheck source=scripts/node-agent-mtls-check.sh
source "$ROOT_DIR/scripts/node-agent-mtls-check.sh"
# shellcheck source=scripts/console-command.sh
source "$ROOT_DIR/scripts/console-command.sh"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
VENV_DIR="$BACKEND_DIR/.venv"
ENV_FILE="$BACKEND_DIR/.env"
ENV_EXAMPLE="$BACKEND_DIR/.env.example"
NODE_ENV_FILE="$BACKEND_DIR/node_agent.env"
NODE_ENV_EXAMPLE="$BACKEND_DIR/node_agent.env.example"
PROXY_ENV_FILE="$BACKEND_DIR/proxy_agent.env"

# shellcheck source=scripts/env-file.sh
source "$ROOT_DIR/scripts/env-file.sh"
PROXY_ENV_EXAMPLE="$BACKEND_DIR/proxy_agent.env.example"
# Сборка интерфейса — одна реализация для установщика и консольного меню (panel_build_frontend).
# shellcheck source=scripts/adminpanel-menu.sh
source "$ROOT_DIR/scripts/adminpanel-menu.sh"

WITH_SYSTEMD=false
WITH_NODE_AGENT=false
WITH_PROXY_AGENT=false
NODE_ONLY=false
PROXY_ONLY=false
# --reinstall уже поставил пакеты, окружение Python и интерфейс до удаления сервисов.
REINSTALL_PREPARED=false
FORCE=false
NON_INTERACTIVE=false
ACCEPT_DEFAULTS=false
UPDATE_REQUESTED=false
# Внутренний флаг: этап 2 полного обновления в уже обновлённом install.sh (файл итога этапа 1).
UPDATE_RESUME_STATE=""
# Стандартный каталог — /opt/AdminPanelAZ; при запуске из клона resolve_project_dir подставит ROOT_DIR
INSTALL_TARGET="${INSTALL_TARGET:-$DEFAULT_INSTALL_TARGET}"
GENERATED_NODE_KEY=""
GENERATED_PROXY_KEY=""
WIZARD_RAN=false
ACTION="install"
PURGE_REPO=false
ENV_BACKUP_DIR=""
# Панель уже стояла до запуска (backend/.env и база); заполняет detect_installed_panel.
PANEL_WAS_INSTALLED=false
# Панель переустанавливается с прежним backend/.env, без мастера.
KEEP_PANEL_SETTINGS=false
EXISTING_PANEL_HANDLED=false
INSTALL_CURRENT_STEP="инициализация"
INSTALL_FATAL_HANDLED=false

log() {
  if [[ "$NON_INTERACTIVE" == true ]] || [[ ! -t 1 ]]; then
    echo "[install] $*"
  else
    print_info "$*"
  fi
}

warn() {
  if [[ "$NON_INTERACTIVE" == true ]] || [[ ! -t 1 ]]; then
    echo "[install] ВНИМАНИЕ: $*" >&2
  else
    print_warn "$*"
  fi
}

install_set_step() {
  INSTALL_CURRENT_STEP="$1"
}

install_on_err() {
  local lineno="${1:-?}"
  local exit_code="${2:-1}"
  if [[ "${INSTALL_FATAL_HANDLED:-false}" == true ]]; then
    return 0
  fi
  INSTALL_FATAL_HANDLED=true

  local cmd="${BASH_COMMAND:-неизвестно}"
  local step="${INSTALL_CURRENT_STEP:-неизвестный шаг}"
  local state_dir="${ADMINPANELAZ_STATE_DIR:-${WIZ_STATE_DIR:-/var/lib/adminpanelaz}}"

  # Подсказки по логам — только для сервисов, которые реально ставились
  local -a log_hints=()
  if declare -F install_controller_selected >/dev/null 2>&1 && install_controller_selected 2>/dev/null; then
    log_hints+=("  journalctl -u adminpanelaz -n 50")
  fi
  if declare -F install_node_selected >/dev/null 2>&1 && install_node_selected 2>/dev/null; then
    log_hints+=("  journalctl -u adminpanelaz-node -n 50")
  fi
  if declare -F install_proxy_selected >/dev/null 2>&1 && install_proxy_selected 2>/dev/null; then
    log_hints+=("  journalctl -u adminpanelaz-proxy -n 50")
  fi
  if [[ ${#log_hints[@]} -eq 0 ]]; then
    log_hints+=("  journalctl -u adminpanelaz -n 50")
  fi
  if [[ "$step" == *frontend* ]]; then
    log_hints+=("  frontend: не хватает RAM (heap out of memory) — swap 2 GB и NODE_OPTIONS=--max-old-space-size=1536," \
      "    либо готовый dist из релиза: sudo ./scripts/panel-frontend-deploy.sh --tag vX.Y.Z")
  fi

  echo >&2
  if declare -F ui_warn_box >/dev/null 2>&1 && [[ "$NON_INTERACTIVE" != true ]] && [[ -t 2 || -t 1 ]]; then
    ui_warn_box "Установка прервана" \
      "Шаг: ${step}" \
      "Строка: ${lineno} (код ${exit_code})" \
      "Команда: ${cmd}" \
      "" \
      "Что проверить:" \
      "${log_hints[@]}" \
      "  ${state_dir}/logs/backend.log" \
      "  Повтор: sudo ./install.sh"
  else
    echo "[install] ОШИБКА: установка прервана" >&2
    echo "[install]   Шаг: ${step}" >&2
    echo "[install]   Строка: ${lineno}, код: ${exit_code}" >&2
    echo "[install]   Команда: ${cmd}" >&2
    echo "[install]   Логи: journalctl -u adminpanelaz -n 50; ${state_dir}/logs/backend.log" >&2
    echo "[install]   Повтор: sudo ./install.sh" >&2
  fi
  exit "${exit_code}"
}

install_on_interrupt() {
  if [[ "${INSTALL_FATAL_HANDLED:-false}" == true ]]; then
    exit 130
  fi
  INSTALL_FATAL_HANDLED=true
  echo >&2
  if declare -F print_warn >/dev/null 2>&1; then
    print_warn "Установка прервана пользователем (Ctrl+C). Шаг: ${INSTALL_CURRENT_STEP:-?}."
    print_info "Можно запустить снова: sudo ./install.sh"
  else
    echo "[install] Прервано пользователем (Ctrl+C). Шаг: ${INSTALL_CURRENT_STEP:-?}." >&2
  fi
  exit 130
}

die() {
  INSTALL_FATAL_HANDLED=true
  local msg="$*"
  echo >&2
  if [[ "$NON_INTERACTIVE" == true ]] || [[ ! -t 1 ]]; then
    echo "[install] ОШИБКА: $msg" >&2
    if [[ -n "${INSTALL_CURRENT_STEP:-}" ]]; then
      echo "[install]   Шаг: ${INSTALL_CURRENT_STEP}" >&2
    fi
  else
    if declare -F ui_warn_box >/dev/null 2>&1; then
      ui_warn_box "Установка прервана" \
        "$msg" \
        "" \
        "Шаг: ${INSTALL_CURRENT_STEP:-?}" \
        "Повтор: sudo ./install.sh"
    else
      print_error "$msg"
    fi
  fi
  exit 1
}

# ERR наследуется в функции; INT/TERM — понятное сообщение при Ctrl+C
set -E
trap 'install_on_err $LINENO $?' ERR
trap 'install_on_interrupt' INT TERM

usage() {
  ui_show_help
}

has_explicit_install_intent() {
  [[ "$NON_INTERACTIVE" == true ]] && return 0
  [[ "$WITH_SYSTEMD" == true ]] && return 0
  [[ "$WITH_NODE_AGENT" == true ]] && return 0
  [[ "$NODE_ONLY" == true ]] && return 0
  [[ "$PROXY_ONLY" == true ]] && return 0
  [[ "${WIZ_INSTALL_TYPE:-}" == "node" ]] && return 0
  [[ "${WIZ_INSTALL_TYPE:-}" == "proxy" ]] && return 0
  return 1
}

require_tty_or_explicit_intent() {
  if [[ -t 0 ]]; then
    return 0
  fi
  if has_explicit_install_intent; then
    return 0
  fi

  cat >&2 <<'EOF'
[install] ОШИБКА: нет TTY (stdin не терминал) — интерактивный мастер и меню недоступны.
Установка через pipe (wget|curl | sudo bash) без явных флагов не поддерживается:
скрипт не может определить тип установки и не будет устанавливать панель «молча».

Рекомендуемый способ (интерактивно):
  wget -qO /tmp/install.sh https://raw.githubusercontent.com/Kirito0098/AdminPanelAZ/refs/heads/main/install.sh
  sudo bash /tmp/install.sh
  # или из клона: cd /opt/AdminPanelAZ && sudo ./install.sh

Без TTY (CI / automation) — передайте явные флаги, например:
  sudo bash install.sh --non-interactive --with-systemd -y
  sudo bash install.sh --node-only --with-systemd -y
  sudo bash install.sh --proxy-only --with-systemd -y

ERROR: no TTY — interactive wizard unavailable.
Do not use wget|curl | sudo bash without flags. Download and run: sudo bash /tmp/install.sh
Or pass explicit flags: --non-interactive --with-systemd, --node-only, or --proxy-only
EOF
  exit 1
}

validate_install_flags() {
  if [[ "$NODE_ONLY" == true && "$WITH_NODE_AGENT" == true ]]; then
    die "--node-only и --with-node-agent несовместимы: --node-only — только node agent без панели; --with-node-agent добавляет агент к панели"
  fi
  if [[ "$PROXY_ONLY" == true && "$NODE_ONLY" == true ]]; then
    die "--proxy-only и --node-only несовместимы: выберите один режим агента"
  fi
  if [[ "$PROXY_ONLY" == true && "$WITH_NODE_AGENT" == true ]]; then
    die "--proxy-only и --with-node-agent несовместимы"
  fi
  if [[ "$UPDATE_REQUESTED" == true ]] \
    && [[ "$ACTION" != install || "$NODE_ONLY" == true || "$PROXY_ONLY" == true || "$WITH_NODE_AGENT" == true ]]; then
    die "--update несовместим с --reinstall, --uninstall, --purge-all, --node-only, --proxy-only и --with-node-agent: роли берутся из установленной системы"
  fi
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --with-systemd)
        WITH_SYSTEMD=true
        ;;
      --with-node-agent)
        WITH_NODE_AGENT=true
        ;;
      --node-only)
        NODE_ONLY=true
        export WIZ_INSTALL_TYPE=node
        ;;
      --proxy-only)
        PROXY_ONLY=true
        export WIZ_INSTALL_TYPE=proxy
        ;;
      --force)
        FORCE=true
        ;;
      --non-interactive)
        NON_INTERACTIVE=true
        ;;
      -y|--yes)
        ACCEPT_DEFAULTS=true
        ;;
      --uninstall)
        ACTION="uninstall"
        ;;
      --purge-all)
        ACTION="purge-all"
        ;;
      --purge)
        PURGE_REPO=true
        if [[ "$ACTION" == "install" ]]; then
          ACTION="uninstall"
        fi
        ;;
      --reinstall)
        ACTION="reinstall"
        ;;
      --update)
        UPDATE_REQUESTED=true
        ;;
      --update-resume=*)
        UPDATE_REQUESTED=true
        UPDATE_RESUME_STATE="${1#*=}"
        ;;
      --help|-h)
        usage
        exit 0
        ;;
      *)
        die "Неизвестный аргумент: $1 (см. --help)"
        ;;
    esac
    shift
  done
}

prompt_yes_no() {
  local prompt="$1"
  local default="${2:-n}"
  local answer=""

  if [[ "$ACCEPT_DEFAULTS" == true ]]; then
    [[ "$default" == "y" ]]
    return $?
  fi

  if [[ "$default" == "y" ]]; then
    read -r -p "$prompt [Y/n]: " answer
    answer="${answer:-y}"
  else
    read -r -p "$prompt [y/N]: " answer
    answer="${answer:-n}"
  fi
  [[ "$answer" == "y" || "$answer" == "Y" || "$answer" == "yes" || "$answer" == "да" ]]
}

show_main_menu() {
  local choice=""
  while true; do
    ui_show_main_menu
    read -r -p "Выберите пункт [1]: " choice
    choice="${choice:-1}"
    case "$choice" in
      1)
        return 0
        ;;
      2)
        run_reinstall_action
        exit $?
        ;;
      3)
        run_uninstall_action
        exit $?
        ;;
      4)
        run_full_purge_action
        exit $?
        ;;
      5)
        usage
        exit 0
        ;;
      *)
        print_warn "Неизвестный пункт: $choice"
        ;;
    esac
  done
}

# База помнит узлы: без /etc/adminpanelaz/mtls поставленная заново панель не свяжется с ними по mTLS.
keep_node_mtls_with_database() {
  local -n _keep_args=$1
  [[ " ${_keep_args[*]} " == *" --purge "* || " ${_keep_args[*]} " == *" --remove-env "* ]] || _keep_args+=(--keep-agent-pki)
}

collect_uninstall_options() {
  local -n _out_args=$1
  _out_args=(--remove-system-config)

  if [[ "$NON_INTERACTIVE" == true ]]; then
    _out_args+=(--purge-state --remove-nginx --remove-firewall --yes)
    if [[ "$PURGE_REPO" == true ]]; then
      _out_args+=(--purge)
    fi
    keep_node_mtls_with_database _out_args
    return 0
  fi

  if [[ "$ACCEPT_DEFAULTS" == true ]]; then
    _out_args+=(--purge-state --remove-nginx --remove-firewall --yes)
    if [[ "$PURGE_REPO" == true ]]; then
      _out_args+=(--purge)
    fi
    keep_node_mtls_with_database _out_args
    return 0
  fi

  ui_show_banner
  ui_section "Полное удаление AdminPanelAZ"
  ui_warn_box "Внимание" \
    "Будут остановлены systemd-сервисы, daemon/watchdog и удалены unit-файлы." \
    "Данные AntiZapret (/root/antizapret и др.) НЕ удаляются."
  echo

  if ui_confirm "Удалить каталоги состояния (/var/lib/adminpanelaz, .runtime)?" "y"; then
    _out_args+=(--purge-state)
  fi
  if ui_confirm "Удалить конфигурацию nginx сайта панели?" "y"; then
    _out_args+=(--remove-nginx)
  fi
  if ui_confirm "Удалить правила firewall AdminPanelAZ (ufw/iptables)?" "y"; then
    _out_args+=(--remove-firewall)
  fi
  if ui_confirm "Удалить backend/.env, node_agent.env и proxy_agent.env?" "n" "true"; then
    _out_args+=(--remove-env)
  fi
  if [[ "$PURGE_REPO" == true ]] || ui_confirm "Удалить каталог проекта $ROOT_DIR (--purge)?" "n" "true"; then
    _out_args+=(--purge)
    PURGE_REPO=true
  fi
  keep_node_mtls_with_database _out_args
}

run_uninstall_action() {
  resolve_project_dir
  ensure_executable_scripts

  local -a uninstall_args=()
  collect_uninstall_options uninstall_args

  log "Запуск удаления..."
  "$ROOT_DIR/scripts/uninstall.sh" "${uninstall_args[@]}"
  rm -f "$(reinstall_pending_file)"
}

collect_full_purge_uninstall_args() {
  local -n _purge_args=$1
  _purge_args=(
    --remove-system-config
    --purge-state
    --remove-nginx
    --remove-firewall
    --remove-backups
    --remove-env
    --purge
    --skip-confirm
  )
}

run_full_purge_action() {
  resolve_project_dir
  ensure_executable_scripts

  if [[ "$NON_INTERACTIVE" != true && "$ACCEPT_DEFAULTS" != true ]]; then
    ui_show_banner
    ui_section "Удалить всё без следов"
    ui_warn_box "Внимание — необратимо" \
      "Будут удалены systemd-сервисы, state dirs, nginx, firewall," \
      "backend/.env, /etc/adminpanelaz, архивы бэкапов панели," \
      "каталог проекта $ROOT_DIR (код, БД, CIDR)." \
      "Данные AntiZapret (/root/antizapret и др.) НЕ удаляются."
    echo
    if ! ui_confirm "Продолжить полное удаление без следов?" "n" "true"; then
      print_info "Удаление отменено."
      exit 0
    fi
  fi

  local -a uninstall_args=()
  collect_full_purge_uninstall_args uninstall_args

  log "Запуск полного удаления без следов..."
  "$ROOT_DIR/scripts/uninstall.sh" "${uninstall_args[@]}"
}

backup_env_for_reinstall() {
  ENV_BACKUP_DIR=""
  local stamp
  stamp="$(date +%Y%m%d-%H%M%S)"
  ENV_BACKUP_DIR="$ROOT_DIR/.reinstall-backup/$stamp"
  install -d -m 700 "$ROOT_DIR/.reinstall-backup" "$ENV_BACKUP_DIR"

  if [[ -f "$ENV_FILE" ]]; then
    cp -a "$ENV_FILE" "$ENV_BACKUP_DIR/.env"
    chmod 600 "$ENV_BACKUP_DIR/.env"
    log "Резервная копия: $ENV_BACKUP_DIR/.env"
  fi
  if [[ -f "$NODE_ENV_FILE" ]]; then
    cp -a "$NODE_ENV_FILE" "$ENV_BACKUP_DIR/node_agent.env"
    chmod 600 "$ENV_BACKUP_DIR/node_agent.env"
    log "Резервная копия: $ENV_BACKUP_DIR/node_agent.env"
  fi
  if [[ -f "$PROXY_ENV_FILE" ]]; then
    cp -a "$PROXY_ENV_FILE" "$ENV_BACKUP_DIR/proxy_agent.env"
    chmod 600 "$ENV_BACKUP_DIR/proxy_agent.env"
    log "Резервная копия: $ENV_BACKUP_DIR/proxy_agent.env"
  fi
}

unit_file_installed() {
  [[ -f "${SYSTEMD_UNIT_DIR:-/etc/systemd/system}/$1.service" ]]
}

reinstall_pending_file() {
  printf '%s' "$ROOT_DIR/.reinstall-backup/unfinished-roles"
}

# Что стоит на сервере: panel, node, proxy. После оборвавшейся переустановки юнитов уже нет — роли помнит файл.
reinstall_roles() {
  local role unit
  for role in panel node proxy; do
    unit=adminpanelaz
    [[ "$role" == panel ]] || unit="adminpanelaz-$role"
    if unit_file_installed "$unit" || grep -qxs "$role" "$(reinstall_pending_file)" || [[ "$role" == panel && "$PANEL_WAS_INSTALLED" == true ]]; then
      printf '%s\n' "$role"
    fi
  done
}

# Переустановка ставит то же, что было: узел не превращается в панель, агенты рядом с панелью возвращаются.
apply_reinstall_roles() {
  local roles=" $1 "
  if [[ "$roles" == *" proxy "* ]]; then
    WITH_PROXY_AGENT=true
  fi
  if [[ "$roles" == *" panel "* || "$NODE_ONLY" == true || "$PROXY_ONLY" == true || -n "${WIZ_INSTALL_TYPE:-}" ]]; then
    return 0
  fi
  if [[ "$roles" == *" node "* ]]; then
    NODE_ONLY=true
    export WIZ_INSTALL_TYPE=node
  elif [[ "$roles" == *" proxy "* ]]; then
    PROXY_ONLY=true
    export WIZ_INSTALL_TYPE=proxy
  fi
}

run_reinstall_action() {
  resolve_project_dir
  ensure_executable_scripts
  detect_installed_panel
  local roles
  roles="$(reinstall_roles | tr '\n' ' ')"

  local interactive=false
  if [[ "$NON_INTERACTIVE" != true && "$ACCEPT_DEFAULTS" != true && -t 0 ]]; then
    interactive=true
    ui_show_banner
    ui_section "Переустановка AdminPanelAZ"
    ui_info_box "" \
      "Резервная копия .env → загрузка пакетов и интерфейса → удаление сервисов и состояния → новая установка."
    echo
    if ! ui_confirm "Продолжить переустановку?" "n"; then
      print_info "Переустановка отменена."
      exit 0
    fi
  fi

  if [[ "$PANEL_WAS_INSTALLED" == true && "$FORCE" != true ]]; then
    if [[ "$interactive" != true ]] \
      || prompt_yes_no "Сохранить настройки панели (домен, HTTPS, порт, модули, пароль)?" "y"; then
      keep_panel_settings
    fi
  fi

  backup_env_for_reinstall
  EXISTING_PANEL_HANDLED=true

  apply_reinstall_roles "$roles"
  if [[ -n "${roles// /}" ]]; then
    WITH_SYSTEMD=true
  fi

  local -a uninstall_args=(--purge-state --keep-agent-pki --skip-confirm)
  if [[ "$roles" == *panel*node* ]]; then
    WITH_NODE_AGENT=true
  fi
  if [[ "$KEEP_PANEL_SETTINGS" != true ]]; then
    # Вопросы — до удаления: отказ в мастере оставляет работающую панель.
    run_wizard_if_needed
    uninstall_args+=(--remove-nginx --remove-firewall)
  fi
  if [[ "$NON_INTERACTIVE" == true || "$ACCEPT_DEFAULTS" == true ]]; then
    uninstall_args+=(--yes)
  fi

  # Всё, чему нужны сеть и место, — пока прежние сервисы работают: сбой здесь их не трогает.
  check_os
  install_system_deps
  setup_backend
  setup_frontend
  REINSTALL_PREPARED=true
  tr ' ' '\n' <<<"$roles" >"$(reinstall_pending_file)"

  log "Удаление перед переустановкой..."
  "$ROOT_DIR/scripts/uninstall.sh" "${uninstall_args[@]}"

  ACTION="install"
  run_install_flow
  log "Прежние файлы настроек: $ENV_BACKUP_DIR"
}

installed_unit_env() {
  local unit="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}/$1.service"
  [[ -f "$unit" ]] || return 0
  sed -n "s/^Environment=$2=//p" "$unit" | head -n 1
}

# Что уже стоит на сервере. Вызывать до удаления сервисов и до мастера: каталоги состояния записаны в unit'ах,
# порт и доступ агентов — в их env-файлах; мастер предложит эти значения вместо стандартных.
detect_installed_panel() {
  local prefix unit_state var
  if panel_is_installed; then
    PANEL_WAS_INSTALLED=true
  fi
  unit_state="$(installed_unit_env adminpanelaz ADMINPANELAZ_STATE_DIR)"
  WIZ_STATE_DIR="${WIZ_STATE_DIR:-${ADMINPANELAZ_STATE_DIR:-$unit_state}}"
  for prefix in NODE PROXY; do
    local file="$NODE_ENV_FILE" unit=adminpanelaz-node
    if [[ "$prefix" == PROXY ]]; then
      file="$PROXY_ENV_FILE" unit=adminpanelaz-proxy
    fi
    unit_state="$(installed_unit_env "$unit" "${prefix}_AGENT_STATE_DIR")"
    var="WIZ_${prefix}_STATE_DIR"
    [[ -n "${!var:-}" || -z "$unit_state" ]] || printf -v "$var" '%s' "$unit_state"
    var="WIZ_${prefix}_AGENT_PORT"
    [[ -n "${!var:-}" ]] || printf -v "$var" '%s' "$(agent_env_value "$file" "${prefix}_AGENT_PORT")"
    var="WIZ_${prefix}_AGENT_ALLOWED_IPS"
    [[ -n "${!var:-}" ]] || printf -v "$var" '%s' "$(agent_env_value "$file" "${prefix}_AGENT_ALLOWED_IPS")"
  done
}

# Рабочая панель, а не остаток прерванной установки: настоящий SECRET_KEY и база.
panel_is_installed() {
  local db
  [[ -f "$ENV_FILE" ]] || return 1
  ! is_placeholder_secret "$(env_get SECRET_KEY)" || return 1
  # Не SQLite: файла базы нет, судим по .env.
  db="$(panel_db_file)" || return 0
  [[ -f "$db" ]]
}

keep_panel_settings() {
  KEEP_PANEL_SETTINGS=true
  BACKEND_PORT="${BACKEND_PORT:-$(env_get BACKEND_PORT)}"
  [[ "$NON_INTERACTIVE" == true ]] || WITH_SYSTEMD=true
  log "Панель уже установлена: настройки backend/.env сохраняются"
}

# База и .env есть, а службы нет: первая установка оборвалась или панель удалили, оставив данные.
# «Обновить» здесь нечего.
offer_unfinished_install() {
  local choice=""
  while true; do
    ui_info_box "Панель не установлена, но её данные на месте" \
      "Прошлая установка не закончена, или панель удалили и оставили данные." \
      "1) Продолжить с мастером (рекомендуется) — база, клиенты и узлы останутся, вопросы зададим заново" \
      "2) Поставить с прежними настройками из backend/.env, без вопросов" \
      "0) Отмена"
    read -r -p "Выберите пункт [1]: " choice
    case "${choice:-1}" in
      1)
        backup_env_for_reinstall
        return 0
        ;;
      2)
        keep_panel_settings
        return 0
        ;;
      0)
        print_info "Ничего не изменено."
        exit 0
        ;;
      *) print_warn "Неизвестный пункт: $choice" ;;
    esac
  done
}

# «Новая установка» поверх рабочей панели: раньше мастер молча сбрасывал домен, HTTPS, портал и пароль.
handle_existing_panel() {
  local choice=""
  if [[ "$EXISTING_PANEL_HANDLED" == true ]]; then
    return 0
  fi
  EXISTING_PANEL_HANDLED=true
  detect_installed_panel
  if [[ -f "$(reinstall_pending_file)" && "$NODE_ONLY" != true && "$PROXY_ONLY" != true && -z "${WIZ_INSTALL_TYPE:-}" ]]; then
    print_warn "Прошлая переустановка оборвалась: сервисы сняты, настройки и база на месте."
    if [[ "$NON_INTERACTIVE" == true || "$ACCEPT_DEFAULTS" == true || ! -t 0 ]] \
      || prompt_yes_no "Продолжить её?" "y"; then
      run_reinstall_action
      exit 0
    fi
  fi
  if [[ "$PANEL_WAS_INSTALLED" != true || "$NODE_ONLY" == true || "$PROXY_ONLY" == true \
    || "${WIZ_INSTALL_TYPE:-}" == node || "${WIZ_INSTALL_TYPE:-}" == proxy ]]; then
    return 0
  fi
  if [[ "$FORCE" == true ]]; then
    backup_env_for_reinstall
    return 0
  fi
  if [[ "$NON_INTERACTIVE" == true || "$ACCEPT_DEFAULTS" == true || ! -t 0 ]]; then
    keep_panel_settings
    return 0
  fi
  if ! unit_file_installed adminpanelaz; then
    offer_unfinished_install
    return 0
  fi
  while true; do
    ui_info_box "На этом сервере уже есть панель" \
      "1) Обновить панель (рекомендуется) — настройки и данные не меняются" \
      "2) Установить поверх с прежними настройками — если панель повреждена" \
      "3) Настроить с нуля — сбросить домен, HTTPS, порт, модули и пароль администратора" \
      "0) Отмена"
    read -r -p "Выберите пункт [1]: " choice
    case "${choice:-1}" in
      1) run_update_action ;;
      2)
        keep_panel_settings
        return 0
        ;;
      3)
        if ui_confirm "Сбросить настройки панели? База, клиенты и узлы останутся, копия .env сохранится." "n"; then
          backup_env_for_reinstall
          return 0
        fi
        ;;
      0)
        print_info "Ничего не изменено."
        exit 0
        ;;
      *) print_warn "Неизвестный пункт: $choice" ;;
    esac
  done
}

# Полное обновление (--update): код и конфигурация сервера по текущим настройкам, без мастера.
# Отдельный процесс: scripts/full-update.sh подключает консольное меню, а у меню и install.sh общие имена функций.
run_update_action() {
  local -a args=()
  if [[ "$ACCEPT_DEFAULTS" == true || "$NON_INTERACTIVE" == true ]]; then
    args+=(--yes)
  fi
  if [[ -n "$UPDATE_RESUME_STATE" ]]; then
    args+=(--resume "$UPDATE_RESUME_STATE")
  fi
  exec env INSTALL_DIR="$ROOT_DIR" "${BASH:-bash}" "$ROOT_DIR/scripts/full-update.sh" "${args[@]}"
}

should_run_wizard() {
  if [[ "$NON_INTERACTIVE" == true ]]; then
    return 1
  fi
  if [[ -t 0 ]]; then
    return 0
  fi
  if [[ "$ACCEPT_DEFAULTS" == true ]]; then
    return 0
  fi
  return 1
}

run_wizard_if_needed() {
  handle_existing_panel
  if [[ "$WIZARD_RAN" == true || "$KEEP_PANEL_SETTINGS" == true ]] || ! should_run_wizard; then
    return 0
  fi

  # shellcheck source=scripts/install-wizard.sh
  source "$ROOT_DIR/scripts/install-wizard.sh"
  WIZ_ACCEPT_DEFAULTS="$ACCEPT_DEFAULTS"
  run_install_wizard
  if [[ "${WIZ_APPLY_CONFIRMED:-false}" != true ]]; then
    exit 0
  fi
  WIZARD_RAN=true
  FORCE=true
}

wiz_env_exported() {
  [[ -n "${WIZ_APP_ENV:-}" || -n "${WIZ_NGINX_MODE:-}" || -n "${WIZ_DDNS_PROVIDER:-}" \
    || "${WIZ_CONFIGURE_FIREWALL:-}" == "true" || -n "${WIZ_ADMIN_USERNAME:-}" \
    || -n "${WIZ_BACKEND_PORT:-}" || -n "${WIZ_INSTALL_TYPE:-}" ]] && return 0
  return 1
}

wiz_config_active() {
  [[ "$WIZARD_RAN" == true ]] && return 0
  wiz_env_exported
}

require_root() {
  if [[ "$(id -u)" -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
      log "Перезапуск с sudo..."
      exec sudo "--preserve-env=$(sudo_env_names)" "$0" "$@"
    fi
    die "Запустите от root: sudo $0"
  fi
}

check_os() {
  if [[ ! -f /etc/os-release ]]; then
    warn "Не удалось определить ОС (/etc/os-release отсутствует)"
    return
  fi

  # shellcheck source=/dev/null
  source /etc/os-release
  local supported=false

  case "${ID:-}" in
    ubuntu)
      if dpkg --compare-versions "${VERSION_ID:-0}" ge "24.04" 2>/dev/null; then
        supported=true
      fi
      ;;
    debian)
      if [[ "${VERSION_ID:-}" -ge 13 ]] 2>/dev/null || [[ "${VERSION_CODENAME:-}" == "trixie" ]] || [[ "${VERSION_CODENAME:-}" == "forky" ]]; then
        supported=true
      fi
      ;;
  esac

  if [[ "$supported" == true ]]; then
    log "ОС: ${PRETTY_NAME:-unknown} — поддерживается"
  else
    warn "ОС ${PRETTY_NAME:-unknown} не в списке протестированных (Ubuntu 24.04–26.04 / Debian 13). Продолжаем на свой риск."
  fi
}

check_antizapret() {
  if [[ "$WIZARD_RAN" == true ]]; then
    return 0
  fi

  local az_path="${ANTIZAPRET_PATH:-/root/antizapret}"
  if [[ -d "$az_path" && -f "$az_path/client.sh" ]]; then
    log "AntiZapret найден: $az_path"
  else
    warn "Каталог AntiZapret не найден ($az_path). Панель запустится, но VPN-функции будут ограничены."
    warn "Установите AntiZapret: https://github.com/GubernievS/AntiZapret-VPN"
  fi
}

# OPENVPN_BACKUP_TCP=y поднимает OpenVPN TCP на 80/443/504/508 — конфликт с nginx панели на 443.
disable_openvpn_backup_tcp_if_port_conflict() {
  if ! wiz_config_active || ! install_controller_selected; then
    return 0
  fi

  local https_port="${WIZ_HTTPS_PUBLIC_PORT:-443}"
  local mode="${WIZ_NGINX_MODE:-none}"
  local az_path="${ANTIZAPRET_PATH:-${WIZ_ANTIZAPRET_PATH:-/root/antizapret}}"
  local setup_file="${az_path}/setup"

  [[ -z "$https_port" || "$https_port" == "443" ]] || return 0

  case "$mode" in
    le|selfsigned|nginx_custom) ;;
    *) return 0 ;;
  esac

  [[ -f "$setup_file" ]] || return 0

  local current
  current="$(grep -E '^[[:space:]]*OPENVPN_BACKUP_TCP=' "$setup_file" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '[:space:]' || true)"
  current="${current%%#*}"
  current="$(printf '%s' "$current" | tr '[:upper:]' '[:lower:]')"
  [[ "$current" == "y" ]] || return 0

  sed -i -E 's/^[[:space:]]*OPENVPN_BACKUP_TCP=.*/OPENVPN_BACKUP_TCP=n/' "$setup_file"

  warn "OPENVPN_BACKUP_TCP отключён: порт 443 нужен панели/nginx."
  warn "Чтобы включить резервные TCP-порты — смените HTTPS_PUBLIC_PORT и верните флаг в UI."

  if command -v ss >/dev/null 2>&1 && ss -tln 2>/dev/null | grep -Eq ':443[[:space:]]'; then
    warn "Порт 443 уже занят. После смены флага примените конфиг AntiZapret (doall.sh) — install сам doall не запускает."
  fi
}

random_hex() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  else
    head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'
  fi
}

ensure_backend_data_dirs() {
  mkdir -p \
    "$BACKEND_DIR/data" \
    "$BACKEND_DIR/data/cidr/list" \
    "$BACKEND_DIR/data/cidr/staging" \
    "$BACKEND_DIR/data/geoip" \
    "${WIZ_BACKUP_ROOT:-/var/backups/adminpanelaz}"
}

init_backend_health_check() {
  BHC_ENV_FILE="$ENV_FILE"
  BHC_WIZ_NGINX_MODE="${WIZ_NGINX_MODE:-}"
  BHC_BACKEND_PORT="${BACKEND_PORT:-}"
  BHC_WIZ_BACKEND_PORT="${WIZ_BACKEND_PORT:-}"
  BHC_BACKEND_LOG="${ADMINPANELAZ_STATE_DIR:-${WIZ_STATE_DIR:-/var/lib/adminpanelaz}}/logs/backend.log"
  # Подпуть API: .env с ACCESS_PATH пишется на шаге nginx, до этого берём WIZ_ACCESS_PATH.
  BHC_ACCESS_PATH="${WIZ_ACCESS_PATH:-}"
  # shellcheck source=scripts/backend-health-check.sh
  source "$ROOT_DIR/scripts/backend-health-check.sh"
}

verify_controller_running() {
  if ! install_controller_selected; then
    return 0
  fi

  local port state_dir health_scheme
  init_backend_health_check
  port="$(bhc_resolve_port)"
  state_dir="${ADMINPANELAZ_STATE_DIR:-${WIZ_STATE_DIR:-/var/lib/adminpanelaz}}"
  health_scheme="$(bhc_primary_scheme)"

  if [[ "$WITH_SYSTEMD" == true ]]; then
    ui_progress_start "Ожидание запуска adminpanelaz (systemd)"
    if bhc_wait_systemd_active adminpanelaz 60; then
      ui_progress_done "Сервис adminpanelaz активен"
    else
      if systemctl is-failed --quiet adminpanelaz 2>/dev/null; then
        die "Сервис adminpanelaz в состоянии failed. Проверьте: journalctl -u adminpanelaz -n 50; ${state_dir}/logs/backend.log"
      fi
      warn "systemctl: adminpanelaz не active за 60 с — продолжаем проверку /api/health"
      ui_progress_done "Проверка health без ожидания systemd"
    fi
  fi

  ui_progress_start "Проверка backend (/api/health)"
  if bhc_wait_health "$port" "/api/health" 90; then
    health_scheme="${BHC_LAST_HEALTH_URL%%://*}"
    ui_progress_done "Backend отвечает на ${BHC_LAST_HEALTH_URL}"
  else
    die "Backend не ответил на /api/health за 90 с (порт ${port}, ожидали ${health_scheme}). Проверьте: systemctl status adminpanelaz; journalctl -u adminpanelaz -n 50; ${state_dir}/logs/backend.log"
  fi

  ui_progress_start "Проверка backend (/api/health/deep)"
  if bhc_wait_health_deep "$port" 30; then
    ui_progress_done "Deep health OK"
  else
    warn "Deep health не ответил за 30 с — проверьте: curl -ks ${health_scheme}://127.0.0.1:${port}/api/health/deep"
    ui_progress_done "Light health OK, deep health пропущен"
  fi
}

install_system_deps() {
  install_set_step "Установка системных зависимостей"
  local py_bin py_mm
  ui_progress_start "Установка системных зависимостей"
  export DEBIAN_FRONTEND=noninteractive
  ap_apt_get update -qq
  # Backend: Ubuntu 24.04 → python3.12; Ubuntu 26.04 → python3.14; Debian 13 → python3.13 (см. scripts/python-runtime.sh)
  ap_apt_get install -y "${ADMINPANELAZ_APT_PACKAGES[@]}"
  if install_proxy_selected; then
    ap_apt_get install -y "${ADMINPANELAZ_PROXY_APT_PACKAGES[@]}"
  fi

  if ! py_mm="$(ap_apt_install_python)"; then
    die "Не удалось установить Python из apt (нужен 3.12 на Ubuntu 24.04, 3.14 на Ubuntu 26.04 или 3.13 на Debian 13: python3.XX{,-venv,-dev}). Либо задайте ADMINPANELAZ_PYTHON_BIN"
  fi
  log "Установлен Python ${py_mm} (пакеты apt)"

  if ! py_bin="$(ap_resolve_python)"; then
    die "После apt не найден подходящий Python (3.12/3.13/3.14). Ubuntu 24.04: python3.12{,-venv,-dev}; Ubuntu 26.04: python3.14{,-venv,-dev}; Debian 13: python3.13{,-venv,-dev}"
  fi
  log "Python для backend: ${py_bin} ($(ap_python_report_version "$py_bin"))"

  if [[ -x "$ROOT_DIR/scripts/setup-vnstat.sh" ]]; then
    chmod +x "$ROOT_DIR/scripts/setup-vnstat.sh"
    "$ROOT_DIR/scripts/setup-vnstat.sh" || warn "setup-vnstat.sh завершился с ошибкой (можно повторить вручную)"
  fi

  # Node.js не ставим заранее: интерфейс обычно приходит готовой сборкой из GitHub, а Node
  # устанавливается по требованию, если придётся собирать на сервере (panel_build_frontend).
  ui_progress_done "Системные зависимости"
}

resolve_project_dir() {
  if [[ -f "$ROOT_DIR/backend/requirements.txt" && -f "$ROOT_DIR/systemd/adminpanelaz.service" ]]; then
    INSTALL_TARGET="$ROOT_DIR"
    return
  fi

  die "Запустите из каталога проекта или скачайте install.sh (клонирование в $DEFAULT_INSTALL_TARGET): см. README"
}

ensure_executable_scripts() {
  chmod +x "$ROOT_DIR/scripts/systemd-exec-panel.sh" "$ROOT_DIR/scripts/systemd-exec-node.sh" "$ROOT_DIR/scripts/systemd-exec-proxy.sh" 2>/dev/null || true
  chmod +x "$ROOT_DIR/scripts/"*.sh 2>/dev/null || true
  chmod +x "$ROOT_DIR/scripts/test-backend-health-check.sh" 2>/dev/null || true
  chmod +x "$ROOT_DIR/scripts/test-install-publish-modes.sh" 2>/dev/null || true
  chmod +x "$ROOT_DIR/scripts/backend-health-check.sh" 2>/dev/null || true
  chmod +x "$ROOT_DIR/scripts/nginx-setup.sh" "$ROOT_DIR/scripts/nginx-common.sh" "$ROOT_DIR/scripts/firewall-setup.sh" 2>/dev/null || true
  chmod +x "$ROOT_DIR/scripts/seed-admin-user.py" "$ROOT_DIR/scripts/seed-wizard-db.py" 2>/dev/null || true
}

env_get() {
  [[ -f "$ENV_FILE" ]] || return 1
  env_file_get "$ENV_FILE" "$1"
}

env_set() {
  env_file_set "$ENV_FILE" "$1" "$2"
}

node_env_set() {
  env_file_set "$NODE_ENV_FILE" "$1" "$2"
}

proxy_env_set() {
  env_file_set "$PROXY_ENV_FILE" "$1" "$2"
}

agent_env_value() {
  env_file_get "$1" "$2"
}

# Сертификат агента не истёк, подписан этим CA и соответствует ключу.
agent_mtls_bundle_valid() {
  local ca="$1" cert="$2" key="$3"
  openssl verify -CAfile "$ca" "$cert" >/dev/null 2>&1 || return 1
  [[ "$(openssl x509 -in "$cert" -noout -pubkey 2>/dev/null)" == "$(openssl pkey -in "$key" -pubout 2>/dev/null)" ]]
}

# agent_env_preserve <env-файл> <NODE|PROXY>
# Ключ, mTLS, порт, каталог состояния и список IP панели переживают пересоздание env-файла из примера:
# иначе панель теряет связь с агентом до ручной перепривязки.
agent_env_preserve() {
  local file="$1" prefix="$2" key ca cert pkey
  AGENT_PRESERVED_KEY=""
  AGENT_PRESERVED_MTLS=()
  AGENT_PRESERVED_PORT="$(agent_env_value "$file" "${prefix}_AGENT_PORT")"
  AGENT_PRESERVED_STATE_DIR="$(agent_env_value "$file" "${prefix}_AGENT_STATE_DIR")"
  AGENT_PRESERVED_ALLOWED_IPS="$(agent_env_value "$file" "${prefix}_AGENT_ALLOWED_IPS")"
  [[ -f "$file" ]] || return 0
  key="$(agent_env_value "$file" "${prefix}_AGENT_API_KEY")"
  if ! is_placeholder_secret "$key"; then
    AGENT_PRESERVED_KEY="$key"
  fi
  [[ "$(agent_env_value "$file" "${prefix}_AGENT_MTLS_ENABLED")" == "true" ]] || return 0
  ca="$(agent_env_value "$file" "${prefix}_AGENT_MTLS_CA_CERT")"
  cert="$(agent_env_value "$file" "${prefix}_AGENT_MTLS_SERVER_CERT")"
  pkey="$(agent_env_value "$file" "${prefix}_AGENT_MTLS_SERVER_KEY")"
  ca="${ca:-/etc/adminpanelaz/mtls/ca.crt}"
  cert="${cert:-/etc/adminpanelaz/mtls/agent.crt}"
  pkey="${pkey:-/etc/adminpanelaz/mtls/agent.key}"
  if agent_mtls_bundle_valid "$ca" "$cert" "$pkey"; then
    AGENT_PRESERVED_MTLS=(
      "${prefix}_AGENT_MTLS_ENABLED=true"
      "${prefix}_AGENT_MTLS_CA_CERT=${ca}"
      "${prefix}_AGENT_MTLS_SERVER_CERT=${cert}"
      "${prefix}_AGENT_MTLS_SERVER_KEY=${pkey}"
    )
  else
    warn "mTLS агента не перенесён: сертификаты ${cert} / ${pkey} отсутствуют, истекли или не от CA ${ca}. Перепривяжите узел в панели."
  fi
}

is_placeholder_secret() {
  local value="$1"
  [[ -z "$value" ]] && return 0
  case "$value" in
    change-me*|CHANGE-ME*|your-secret*|YOUR-SECRET*)
      return 0
      ;;
  esac
  return 1
}

# Правила панели в production (password_policy.py, security_bootstrap.py): слабый
# DEFAULT_ADMIN_PASSWORD не даёт панели стартовать. Словарь слабых паролей панели
# целиком отсекается длиной и требованием букв и цифр.
admin_password_is_weak() {
  local pw="$1" user="${2:-}" lowered
  is_placeholder_secret "$pw" && return 0
  lowered="${pw,,}"
  [[ -n "$user" && "$lowered" == "${user,,}" ]] && return 0
  (( ${#pw} >= 8 )) || return 0
  [[ "$pw" =~ [A-Za-z] && "$pw" =~ [0-9] ]] || return 0
  return 1
}

generate_admin_password() {
  local pw
  while true; do
    pw="$(random_hex | cut -c1-16)"
    [[ "$pw" =~ [a-f] && "$pw" =~ [0-9] ]] && break
  done
  printf '%s\n' "$pw"
}

# Файл SQLite панели из DATABASE_URL; для другой СУБД — код 1.
panel_db_file() {
  local url path
  url="$(env_get DATABASE_URL)"
  url="${url:-sqlite:///./data/adminpanel.db}"
  [[ "$url" == sqlite:///* ]] || return 1
  path="${url#sqlite:///}"
  [[ "$path" == /* ]] || path="${BACKEND_DIR}/${path#./}"
  printf '%s\n' "$path"
}

# Пароль администратора, когда WIZ_* пришли из окружения без мастера. Слабый пароль
# (из WIZ_ADMIN_PASSWORD или .env) заменяется: с ним панель в production не стартует.
# Пустой генерируется только для новой БД: seed-admin-user.py --bootstrap при пустом
# пароле оставляет прежний пароль существующего администратора, а нового создать не может.
resolve_wiz_admin_password() {
  local pw="${WIZ_ADMIN_PASSWORD:-}" origin=WIZ_ADMIN_PASSWORD db
  if [[ -z "$pw" ]]; then
    pw="$(env_get DEFAULT_ADMIN_PASSWORD)"
    origin=DEFAULT_ADMIN_PASSWORD
  fi
  if [[ -n "$pw" ]]; then
    if admin_password_is_weak "$pw" "${WIZ_ADMIN_USERNAME:-}"; then
      warn "${origin} не проходит политику паролей — сгенерирован случайный пароль администратора"
      pw="$(generate_admin_password)"
    fi
  elif db="$(panel_db_file)" && [[ ! -f "$db" ]]; then
    pw="$(generate_admin_password)"
    log "Сгенерирован пароль администратора"
  fi
  WIZ_ADMIN_PASSWORD="$pw"
}

install_controller_selected() {
  if [[ "$NODE_ONLY" == true || "$PROXY_ONLY" == true ]] \
    || [[ "${WIZ_INSTALL_TYPE:-controller}" == "node" || "${WIZ_INSTALL_TYPE:-}" == "proxy" ]]; then
    if [[ "$WIZARD_RAN" == true ]]; then
      wizard_install_controller
      return $?
    fi
    return 1
  fi
  if [[ "$WIZARD_RAN" == true ]]; then
    wizard_install_controller
    return $?
  fi
  return 0
}

install_node_selected() {
  if [[ "$PROXY_ONLY" == true ]] || [[ "${WIZ_INSTALL_TYPE:-}" == "proxy" ]]; then
    return 1
  fi
  if [[ "$NODE_ONLY" == true ]] || [[ "${WIZ_INSTALL_TYPE:-}" == "node" ]]; then
    if [[ "$WIZARD_RAN" == true ]]; then
      wizard_install_node
      return $?
    fi
    return 0
  fi
  if [[ "$WIZARD_RAN" == true ]]; then
    wizard_install_node
    return $?
  fi
  [[ "$WITH_NODE_AGENT" == true ]]
}

install_proxy_selected() {
  [[ "${WITH_PROXY_AGENT:-false}" != true ]] || return 0
  if [[ "$PROXY_ONLY" == true ]] || [[ "${WIZ_INSTALL_TYPE:-}" == "proxy" ]]; then
    if [[ "$WIZARD_RAN" == true ]]; then
      wizard_install_proxy
      return $?
    fi
    return 0
  fi
  if [[ "$WIZARD_RAN" == true ]]; then
    wizard_install_proxy
    return $?
  fi
  return 1
}

_wiz_should_apply() {
  local wiz_var="$1"
  [[ "$WIZARD_RAN" == true || -n "${!wiz_var:-}" ]]
}

apply_wiz_scenario_preset() {
  local preset="${1:-home}"
  local script="$ROOT_DIR/scripts/apply-scenario-preset.py"
  if [[ ! -f "$script" ]]; then
    die "Не найден $script"
  fi
  if [[ ! -f "$ENV_FILE" ]]; then
    die "Не найден $ENV_FILE для сценария"
  fi
  log "Применение scenario preset: $preset (scripts/apply-scenario-preset.py)"
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    die "Для применения сценария требуется окружение backend в $VENV_DIR"
  fi
  PYTHONPATH="$BACKEND_DIR" "$VENV_DIR/bin/python" "$script" "$preset" --env "$ENV_FILE"
}

apply_wiz_env_settings() {
  if _wiz_should_apply WIZ_APP_ENV; then
    env_set APP_ENV "$WIZ_APP_ENV"
  fi
  if _wiz_should_apply WIZ_ANTIZAPRET_PATH; then
    env_set ANTIZAPRET_PATH "$WIZ_ANTIZAPRET_PATH"
  fi
  if _wiz_should_apply WIZ_CORS_ORIGINS; then
    env_set CORS_ORIGINS "$WIZ_CORS_ORIGINS"
  fi
  if _wiz_should_apply WIZ_ALLOW_INTERNAL_NODES; then
    env_set ALLOW_INTERNAL_NODES "$WIZ_ALLOW_INTERNAL_NODES"
  fi
  if _wiz_should_apply WIZ_ADMIN_USERNAME; then
    env_set DEFAULT_ADMIN_USERNAME "$WIZ_ADMIN_USERNAME"
    resolve_wiz_admin_password
    if [[ -n "$WIZ_ADMIN_PASSWORD" ]]; then
      env_set DEFAULT_ADMIN_PASSWORD "$WIZ_ADMIN_PASSWORD"
    fi
    # Мастер не подключён при --non-interactive: дефолт тот же, что WIZ_ADMIN_MUST_CHANGE_PASSWORD в install-wizard.sh.
    env_set DEFAULT_ADMIN_MUST_CHANGE_PASSWORD "${WIZ_ADMIN_MUST_CHANGE_PASSWORD:-true}"
  fi
  if _wiz_should_apply WIZ_BACKEND_HOST; then
    env_set BACKEND_HOST "$WIZ_BACKEND_HOST"
  fi
  if _wiz_should_apply WIZ_BACKEND_PORT; then
    env_set BACKEND_PORT "$WIZ_BACKEND_PORT"
  fi
  if [[ "$WIZARD_RAN" == true && "${WIZ_BEHIND_NGINX:-false}" == "true" ]] \
    || [[ -n "${WIZ_BEHIND_NGINX:-}" && "${WIZ_BEHIND_NGINX:-false}" == "true" ]]; then
    env_set BEHIND_NGINX "true"
    env_set TRUSTED_PROXY_IPS "127.0.0.1"
    env_set FORWARDED_ALLOW_IPS "127.0.0.1"
  elif [[ "$WIZARD_RAN" == true && "${WIZ_BEHIND_NGINX:-false}" == "false" ]]; then
    env_set BEHIND_NGINX "false"
  fi
  if [[ "$WIZARD_RAN" == true && "${WIZ_UVICORN_WORKERS:-1}" -gt 1 ]] \
    || [[ -n "${WIZ_UVICORN_WORKERS:-}" && "${WIZ_UVICORN_WORKERS:-1}" -gt 1 ]]; then
    env_set UVICORN_WORKERS "$WIZ_UVICORN_WORKERS"
  fi
  if _wiz_should_apply WIZ_BACKUP_ROOT; then
    env_set BACKUP_ROOT "$WIZ_BACKUP_ROOT"
  fi
  if _wiz_should_apply WIZ_CIDR_DB_REFRESH_ENABLED; then
    env_set CIDR_DB_REFRESH_ENABLED "$WIZ_CIDR_DB_REFRESH_ENABLED"
    env_set CIDR_DB_REFRESH_HOUR "$WIZ_CIDR_DB_REFRESH_HOUR"
    env_set CIDR_DB_REFRESH_MINUTE "$WIZ_CIDR_DB_REFRESH_MINUTE"
    env_set CIDR_DB_REFRESH_INTERVAL_DAYS "${WIZ_CIDR_DB_REFRESH_INTERVAL_DAYS:-1}"
  fi
  if _wiz_should_apply WIZ_TRAFFIC_SYNC_ENABLED; then
    env_set TRAFFIC_SYNC_ENABLED "$WIZ_TRAFFIC_SYNC_ENABLED"
  fi
  if _wiz_should_apply WIZ_NODE_AGENT_PORT; then
    env_set NODE_AGENT_PORT "$WIZ_NODE_AGENT_PORT"
  fi
  if [[ "$WIZARD_RAN" == true && "$WIZ_ENFORCE_PASSWORD_POLICY" == true ]] \
    || [[ "${WIZ_ENFORCE_PASSWORD_POLICY:-}" == "true" ]]; then
    env_set ENFORCE_PASSWORD_POLICY "true"
  fi
  local app_env="${WIZ_APP_ENV:-development}"
  if [[ "$app_env" == "production" ]] && { [[ "$WIZARD_RAN" == true ]] || [[ -n "${WIZ_APP_ENV:-}" ]]; }; then
    env_set AUTH_RATE_LIMIT_ENABLED "true"
    env_set SECURITY_HEADERS_ENABLED "true"
    env_set AUDIT_LOG_ENABLED "true"
    # Secure refresh cookie only when the browser will see HTTPS. http_direct is plain HTTP —
    # Secure=true makes the browser drop the cookie and kicks users out on tab focus / refresh.
    local publish_mode="${WIZ_NGINX_MODE:-http_direct}"
    if [[ "${KEEP_PANEL_SETTINGS:-false}" == true && -z "${WIZ_NGINX_MODE:-}" ]]; then
      : # публикация работающей панели не меняется — и cookie тоже
    elif [[ "$publish_mode" == "http_direct" || "$publish_mode" == "none" || -z "$publish_mode" ]]; then
      env_set REFRESH_TOKEN_COOKIE_SECURE "false"
    else
      env_set REFRESH_TOKEN_COOKIE_SECURE "true"
    fi
  fi
  if _wiz_should_apply WIZ_NODE_AGENT_API_KEY; then
    env_set NODE_AGENT_API_KEY "$WIZ_NODE_AGENT_API_KEY"
  fi
  if _wiz_should_apply WIZ_AUTH_RATE_LIMIT_BACKEND; then
    env_set AUTH_RATE_LIMIT_BACKEND "$WIZ_AUTH_RATE_LIMIT_BACKEND"
  fi
  if _wiz_should_apply WIZ_API_RATE_LIMIT_BACKEND; then
    env_set API_RATE_LIMIT_BACKEND "$WIZ_API_RATE_LIMIT_BACKEND"
  fi
  if _wiz_should_apply WIZ_REDIS_URL; then
    env_set REDIS_URL "$WIZ_REDIS_URL"
  fi
  if [[ "$WIZARD_RAN" == true && -n "${WIZ_SCENARIO_PRESET:-}" ]] \
    || _wiz_should_apply WIZ_SCENARIO_PRESET; then
    apply_wiz_scenario_preset "${WIZ_SCENARIO_PRESET:-home}"
    if [[ "$WIZARD_RAN" == true && "${WIZ_SCENARIO_PRESET:-home}" != "panel_only" ]]; then
      if [[ -n "${WIZ_TRAFFIC_SYNC_ENABLED:-}" ]]; then
        env_set TRAFFIC_SYNC_ENABLED "$WIZ_TRAFFIC_SYNC_ENABLED"
      fi
      if [[ -n "${WIZ_CIDR_DB_REFRESH_ENABLED:-}" ]]; then
        env_set CIDR_DB_REFRESH_ENABLED "$WIZ_CIDR_DB_REFRESH_ENABLED"
      fi
    fi
  fi
  if [[ "$WIZARD_RAN" == true && -n "${WIZ_TELEGRAM_ENABLED:-}" ]] \
    || _wiz_should_apply WIZ_TELEGRAM_ENABLED; then
    env_set FEATURE_TELEGRAM_ENABLED "$WIZ_TELEGRAM_ENABLED"
  fi
  if [[ "${WIZ_NODE_AGENT_MTLS_ENABLED:-false}" == "true" ]] \
    && { [[ "$WIZARD_RAN" == true ]] || _wiz_should_apply WIZ_NODE_AGENT_MTLS_ENABLED; }; then
    env_set NODE_AGENT_MTLS_ENABLED "true"
  fi
  if [[ "${WIZ_NODE_API_KEY_ROTATION_DAYS:-0}" != "0" ]] \
    && { [[ "$WIZARD_RAN" == true ]] || [[ -n "${WIZ_NODE_API_KEY_ROTATION_DAYS:-}" ]]; }; then
    env_set NODE_API_KEY_ROTATION_DAYS "$WIZ_NODE_API_KEY_ROTATION_DAYS"
  fi
  if [[ "$WIZARD_RAN" == true && "${WIZ_INSTALL_TYPE:-controller}" == "controller" ]]; then
    if [[ "${WIZ_REQUIRE_ANTIZAPRET:-false}" == "true" ]]; then
      env_set LOCAL_ANTIZAPRET_ENABLED "true"
    else
      env_set LOCAL_ANTIZAPRET_ENABLED "false"
    fi
  fi
}

reset_env_from_example() {
  # SECRET_KEY is the Fernet root for node API keys, SSH keys and TOTP secrets stored in the DB.
  # DATABASE_URL и PORTAL_DOMAIN описывают данные, которые сброс настроек не удаляет: базу и сайт портала.
  local preserved_secret_key key value
  local -a kept=()
  preserved_secret_key="$(env_get SECRET_KEY)"
  for key in DATABASE_URL PORTAL_DOMAIN; do
    value="$(env_get "$key")"
    [[ -z "$value" ]] || kept+=("$key=$value")
  done
  # Публикация снимет прежний сайт: из нового .env его домен уже не узнать.
  NGINX_PREVIOUS_DOMAIN="$(env_get DOMAIN)"
  export NGINX_PREVIOUS_DOMAIN
  cp "$ENV_EXAMPLE" "$ENV_FILE"
  for value in "${kept[@]}"; do
    env_set "${value%%=*}" "${value#*=}"
  done
  if ! is_placeholder_secret "$preserved_secret_key"; then
    env_set SECRET_KEY "$preserved_secret_key"
    log "SECRET_KEY сохранён из прежнего backend/.env"
  fi
}

setup_env() {
  install_set_step "Настройка backend/.env"
  if ! install_controller_selected; then
    log "Режим без панели (node/proxy agent): пропуск backend/.env"
    return 0
  fi

  if [[ ! -f "$ENV_EXAMPLE" ]]; then
    die "Не найден $ENV_EXAMPLE"
  fi

  local keep_existing=false env_existed=false
  if [[ -f "$ENV_FILE" && "$FORCE" != true ]]; then
    env_existed=true
    # Без базы это остаток прерванной установки: значения ещё надо заполнить.
    if panel_is_installed; then
      keep_existing=true
    fi
    log "backend/.env уже существует — не перезаписываем (флаг --force для перезаписи)"
  elif [[ -f "$ENV_FILE" && "$FORCE" == true ]]; then
    log "Перезапись backend/.env из .env.example (--force)"
    reset_env_from_example
  else
    log "Создание backend/.env из .env.example"
    cp "$ENV_EXAMPLE" "$ENV_FILE"
  fi
  chmod 600 "$ENV_FILE"

  local secret_key
  secret_key="$(env_get SECRET_KEY)"
  if is_placeholder_secret "$secret_key"; then
    secret_key="$(random_hex)"
    env_set SECRET_KEY "$secret_key"
    log "Сгенерирован SECRET_KEY"
  fi

  if wiz_config_active; then
    apply_wiz_env_settings
  elif [[ "$keep_existing" == true ]]; then
    [[ -z "${ANTIZAPRET_PATH:-}" ]] || env_set ANTIZAPRET_PATH "$ANTIZAPRET_PATH"
  else
    local az_path="${ANTIZAPRET_PATH:-/root/antizapret}"
    env_set ANTIZAPRET_PATH "$az_path"

    local backend_port="${BACKEND_PORT:-8000}"
    env_set CORS_ORIGINS "http://127.0.0.1:${backend_port},http://localhost:${backend_port},http://127.0.0.1:5173,http://localhost:5173"
    env_set BACKEND_HOST "127.0.0.1"

    if [[ "$NON_INTERACTIVE" == true ]]; then
      env_set LOCAL_ANTIZAPRET_ENABLED "false"
      local app_env="${WIZ_APP_ENV:-}"
      if [[ -z "$app_env" && "$env_existed" == true ]]; then
        app_env="$(env_get APP_ENV || true)"
      fi
      [[ -n "$app_env" ]] || app_env="production"
      env_set APP_ENV "$app_env"
      local admin_user admin_pw
      admin_user="$(env_get DEFAULT_ADMIN_USERNAME)"
      admin_pw="$(env_get DEFAULT_ADMIN_PASSWORD)"
      [[ -n "$admin_user" ]] || admin_user="admin"
      if is_placeholder_secret "$admin_pw" || [[ -z "$admin_pw" ]]; then
        admin_pw="$(generate_admin_password)"
        log "Non-interactive: сгенерирован пароль администратора"
      fi
      env_set DEFAULT_ADMIN_USERNAME "$admin_user"
      env_set DEFAULT_ADMIN_PASSWORD "$admin_pw"
      env_set DEFAULT_ADMIN_MUST_CHANGE_PASSWORD "true"
      export WIZ_ADMIN_USERNAME="$admin_user"
      export WIZ_ADMIN_PASSWORD="$admin_pw"
    fi
  fi

  if [[ -f "$ROOT_DIR/scripts/env_defaults.sh" ]]; then
    # shellcheck source=scripts/env_defaults.sh
    source "$ROOT_DIR/scripts/env_defaults.sh"
    ensure_env_defaults
    log "Добавлены значения по умолчанию из scripts/env_defaults.sh (AdminAntizapret 1.9.0)"
  fi

  if [[ "$NON_INTERACTIVE" == true && "$keep_existing" != true ]] && ! wiz_config_active; then
    if [[ -f "$ROOT_DIR/scripts/apply-scenario-preset.py" ]]; then
      apply_wiz_scenario_preset "panel_only"
    fi
    env_set LOCAL_ANTIZAPRET_ENABLED "false"
  fi

  ensure_backend_data_dirs
}

setup_node_env() {
  if ! install_node_selected; then
    return 0
  fi

  agent_env_preserve "$NODE_ENV_FILE" NODE
  log "Создание $NODE_ENV_FILE"
  if [[ -f "$NODE_ENV_EXAMPLE" ]]; then
    cp "$NODE_ENV_EXAMPLE" "$NODE_ENV_FILE"
  else
    : >"$NODE_ENV_FILE"
  fi
  chmod 600 "$NODE_ENV_FILE"

  local api_key="${WIZ_NODE_AGENT_API_KEY:-${NODE_AGENT_API_KEY:-}}"
  if is_placeholder_secret "$api_key" && [[ -n "$AGENT_PRESERVED_KEY" ]]; then
    api_key="$AGENT_PRESERVED_KEY"
    log "NODE_AGENT_API_KEY сохранён из прежнего $NODE_ENV_FILE"
  fi
  if is_placeholder_secret "$api_key"; then
    api_key="$(random_hex)"
    log "Сгенерирован NODE_AGENT_API_KEY"
  fi

  local az_path="${WIZ_ANTIZAPRET_PATH:-${ANTIZAPRET_PATH:-/root/antizapret}}"
  local node_port="${WIZ_NODE_AGENT_PORT:-${NODE_AGENT_PORT:-${AGENT_PRESERVED_PORT:-9100}}}"
  local node_state="${WIZ_NODE_STATE_DIR:-${NODE_AGENT_STATE_DIR:-${AGENT_PRESERVED_STATE_DIR:-$ROOT_DIR/.runtime/node}}}"

  node_env_set NODE_AGENT_API_KEY "$api_key"
  node_env_set ANTIZAPRET_PATH "$az_path"
  node_env_set NODE_AGENT_PORT "$node_port"
  node_env_set NODE_AGENT_STATE_DIR "$node_state"
  node_env_set NODE_AGENT_HOST "0.0.0.0"
  node_env_set NODE_AGENT_MODE "prod"

  # «-» в мастере снимает ограничение, пустое значение оставляет прежнее.
  local allowed_ips="${WIZ_NODE_AGENT_ALLOWED_IPS:-$AGENT_PRESERVED_ALLOWED_IPS}"
  if [[ -n "$allowed_ips" && "$allowed_ips" != "-" ]]; then
    node_env_set NODE_AGENT_ALLOWED_IPS "$allowed_ips"
  fi
  if [[ "${WIZ_NODE_AGENT_MTLS_ENABLED:-false}" == "true" ]]; then
    node_env_set NODE_AGENT_MTLS_ENABLED "true"
  fi
  local line
  for line in "${AGENT_PRESERVED_MTLS[@]}"; do
    node_env_set "${line%%=*}" "${line#*=}"
  done
  local mtls_warning
  mtls_warning="$(node_agent_mtls_warning "$NODE_ENV_FILE")"
  if [[ -n "$mtls_warning" ]]; then
    warn "$mtls_warning"
  fi

  GENERATED_NODE_KEY="$api_key"
  export NODE_AGENT_API_KEY="$api_key"
  # Unit и сводка установки берут порт отсюда.
  export NODE_AGENT_PORT="$node_port"
}

setup_proxy_env() {
  if ! install_proxy_selected; then
    return 0
  fi

  agent_env_preserve "$PROXY_ENV_FILE" PROXY
  log "Создание $PROXY_ENV_FILE"
  if [[ -f "$PROXY_ENV_EXAMPLE" ]]; then
    cp "$PROXY_ENV_EXAMPLE" "$PROXY_ENV_FILE"
  else
    : >"$PROXY_ENV_FILE"
  fi
  chmod 600 "$PROXY_ENV_FILE"

  local api_key="${WIZ_PROXY_AGENT_API_KEY:-${PROXY_AGENT_API_KEY:-}}"
  if is_placeholder_secret "$api_key" && [[ -n "$AGENT_PRESERVED_KEY" ]]; then
    api_key="$AGENT_PRESERVED_KEY"
    log "PROXY_AGENT_API_KEY сохранён из прежнего $PROXY_ENV_FILE"
  fi
  if is_placeholder_secret "$api_key"; then
    api_key="$(random_hex)"
    log "Сгенерирован PROXY_AGENT_API_KEY"
  fi

  local proxy_port="${WIZ_PROXY_AGENT_PORT:-${PROXY_AGENT_PORT:-${AGENT_PRESERVED_PORT:-9101}}}"
  local proxy_state="${WIZ_PROXY_STATE_DIR:-${PROXY_AGENT_STATE_DIR:-${AGENT_PRESERVED_STATE_DIR:-$ROOT_DIR/.runtime/proxy}}}"

  proxy_env_set PROXY_AGENT_API_KEY "$api_key"
  proxy_env_set PROXY_AGENT_PORT "$proxy_port"
  proxy_env_set PROXY_AGENT_STATE_DIR "$proxy_state"
  proxy_env_set PROXY_AGENT_HOST "0.0.0.0"
  proxy_env_set PROXY_AGENT_MODE "prod"

  # «-» в мастере снимает ограничение, пустое значение оставляет прежнее.
  local allowed_ips="${WIZ_PROXY_AGENT_ALLOWED_IPS:-$AGENT_PRESERVED_ALLOWED_IPS}"
  if [[ -n "$allowed_ips" && "$allowed_ips" != "-" ]]; then
    proxy_env_set PROXY_AGENT_ALLOWED_IPS "$allowed_ips"
  fi
  if [[ "${WIZ_PROXY_AGENT_MTLS_ENABLED:-false}" == "true" ]]; then
    proxy_env_set PROXY_AGENT_MTLS_ENABLED "true"
  fi
  local line
  for line in "${AGENT_PRESERVED_MTLS[@]}"; do
    proxy_env_set "${line%%=*}" "${line#*=}"
  done

  GENERATED_PROXY_KEY="$api_key"
  export PROXY_AGENT_API_KEY="$api_key"
  export PROXY_AGENT_PORT="$proxy_port"
}

setup_backend() {
  install_set_step "Настройка backend (Python ${ADMINPANELAZ_PYTHON_VERSION} venv)"
  ui_progress_start "Настройка backend (Python ${ADMINPANELAZ_PYTHON_VERSION} venv)"
  ap_ensure_venv "$VENV_DIR"

  # shellcheck source=/dev/null
  source "$VENV_DIR/bin/activate"
  pip install -q --upgrade pip
  pip install -q -r "$BACKEND_DIR/requirements.txt"
  ensure_backend_data_dirs
  ui_progress_done "Backend (Python ${ADMINPANELAZ_PYTHON_VERSION} venv)"
}

seed_admin_user_from_env() {
  if ! install_controller_selected; then
    return 0
  fi
  if [[ "$WIZARD_RAN" != true ]] && ! wiz_env_exported; then
    if [[ "$NON_INTERACTIVE" != true ]]; then
      return 0
    fi
  fi

  # --bootstrap записал бы в базу пароль из .env поверх того, который администратор давно сменил.
  if [[ "$PANEL_WAS_INSTALLED" == true && "$WIZARD_RAN" != true \
    && -z "${WIZ_ADMIN_USERNAME:-}" && -z "${WIZ_ADMIN_PASSWORD:-}" ]]; then
    log "Администратор панели не менялся"
    return 0
  fi

  log "Синхронизация учётной записи администратора (мастер → БД)..."
  ensure_backend_data_dirs
  (cd "$BACKEND_DIR" && "$VENV_DIR/bin/python" "$ROOT_DIR/scripts/seed-admin-user.py" --bootstrap) \
    || die "Не удалось создать/обновить администратора в БД"
}

seed_wizard_db_settings() {
  if ! wiz_config_active || ! install_controller_selected; then
    return 0
  fi
  log "Применение настроек мастера в БД (Telegram, auto-backup)..."
  (
    cd "$BACKEND_DIR" || exit 1
    WIZ_TELEGRAM_ENABLED="${WIZ_TELEGRAM_ENABLED:-false}" \
    WIZ_TELEGRAM_BOT_TOKEN="${WIZ_TELEGRAM_BOT_TOKEN:-}" \
    WIZ_TELEGRAM_CHAT_ID="${WIZ_TELEGRAM_CHAT_ID:-}" \
    WIZ_AUTO_BACKUP_ENABLED="${WIZ_AUTO_BACKUP_ENABLED:-true}" \
    WIZ_AUTO_BACKUP_DAYS="${WIZ_AUTO_BACKUP_DAYS:-7}" \
      "$VENV_DIR/bin/python" "$ROOT_DIR/scripts/seed-wizard-db.py"
  ) || warn "Не удалось записать настройки в БД"
}

# scenario preset пишется только в .env; без AppSetting панель показывает «Кастомный», grace = 0.
sync_scenario_db_settings() {
  local script="$ROOT_DIR/scripts/sync-scenario-db.py"
  if ! install_controller_selected || [[ ! -f "$script" ]]; then
    return 0
  fi
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    return 0
  fi
  log "Синхронизация сценария с БД (grace-период неактивных)..."
  (cd "$BACKEND_DIR" && "$VENV_DIR/bin/python" "$script") \
    || warn "Не удалось синхронизировать сценарий с БД — примените пресет из настроек"
}

setup_frontend() {
  if ! install_controller_selected; then
    log "Режим без панели (node/proxy agent): пропуск сборки frontend"
    return 0
  fi

  install_set_step "Настройка frontend (npm ci / build)"
  ui_progress_start "Сборка frontend (npm ci / npm run build:all)"
  if panel_build_frontend reuse-deps; then
    panel_update_mark_finished
    ui_progress_done "Frontend собран: $FRONTEND_DIR/dist + tg_mini"
  elif [[ -f "$FRONTEND_DIR/dist/index.html" ]]; then
    warn "Frontend не пересобран, но $FRONTEND_DIR/dist/index.html есть — продолжаю установку (панель поднимется на готовом dist)"
    ui_progress_done "Frontend: остаётся готовый dist"
  else
    die "Сборка frontend не удалась и готового $FRONTEND_DIR/dist/index.html нет — установка прервана"
  fi
}

setup_runtime_dirs() {
  local state_dir="${ADMINPANELAZ_STATE_DIR:-${WIZ_STATE_DIR:-$ROOT_DIR/.runtime}}"
  if install_controller_selected; then
    mkdir -p "$state_dir/logs" "$state_dir/run"
  fi
  if install_node_selected; then
    local node_state="${NODE_AGENT_STATE_DIR:-${WIZ_NODE_STATE_DIR:-$ROOT_DIR/.runtime/node}}"
    mkdir -p "$node_state/logs" "$node_state/run"
  fi
  if install_proxy_selected; then
    local proxy_state="${PROXY_AGENT_STATE_DIR:-${WIZ_PROXY_STATE_DIR:-$ROOT_DIR/.runtime/proxy}}"
    mkdir -p "$proxy_state/logs" "$proxy_state/run"
  fi
}

setup_systemd() {
  install_set_step "Установка systemd-сервиса панели"
  if ! install_controller_selected; then
    return 0
  fi

  log "Установка systemd unit для controller..."
  INSTALL_FROM_INSTALL_SH=1 \
    INSTALL_USER="${INSTALL_USER:-root}" \
    ADMINPANELAZ_STATE_DIR="${ADMINPANELAZ_STATE_DIR:-${WIZ_STATE_DIR:-/var/lib/adminpanelaz}}" \
    BACKEND_HOST="${BACKEND_HOST:-${WIZ_BACKEND_HOST:-127.0.0.1}}" \
    BACKEND_PORT="${BACKEND_PORT:-${WIZ_BACKEND_PORT:-8000}}" \
    UVICORN_WORKERS="${UVICORN_WORKERS:-${WIZ_UVICORN_WORKERS:-1}}" \
    "$ROOT_DIR/scripts/install-systemd.sh"
  bash "$ROOT_DIR/scripts/certbot-deploy-hook.sh" --install || warn "Hook certbot не установлен"
}

setup_node_agent_systemd() {
  if ! install_node_selected; then
    return 0
  fi

  install_set_step "Установка systemd-сервиса node agent"

  local api_key="${GENERATED_NODE_KEY:-${NODE_AGENT_API_KEY:-}}"
  if is_placeholder_secret "$api_key"; then
    api_key="$(random_hex)"
    log "Сгенерирован NODE_AGENT_API_KEY для node agent"
    node_env_set NODE_AGENT_API_KEY "$api_key"
  fi

  log "Установка systemd unit для node agent..."
  INSTALL_FROM_INSTALL_SH=1 \
    INSTALL_USER="${INSTALL_USER:-root}" \
    NODE_AGENT_STATE_DIR="${NODE_AGENT_STATE_DIR:-${WIZ_NODE_STATE_DIR:-/var/lib/adminpanelaz-node}}" \
    NODE_AGENT_PORT="${NODE_AGENT_PORT:-${WIZ_NODE_AGENT_PORT:-9100}}" \
    NODE_AGENT_API_KEY="$api_key" \
    "$ROOT_DIR/scripts/install-node-systemd.sh"

  GENERATED_NODE_KEY="$api_key"
}

setup_proxy_agent_systemd() {
  if ! install_proxy_selected; then
    return 0
  fi

  install_set_step "Установка systemd-сервиса proxy_agent"

  local api_key="${GENERATED_PROXY_KEY:-${PROXY_AGENT_API_KEY:-}}"
  if is_placeholder_secret "$api_key"; then
    api_key="$(random_hex)"
    log "Сгенерирован PROXY_AGENT_API_KEY для proxy_agent"
    proxy_env_set PROXY_AGENT_API_KEY "$api_key"
  fi

  log "Установка systemd unit для proxy_agent..."
  INSTALL_FROM_INSTALL_SH=1 \
    INSTALL_USER="${INSTALL_USER:-root}" \
    PROXY_AGENT_STATE_DIR="${PROXY_AGENT_STATE_DIR:-${WIZ_PROXY_STATE_DIR:-/var/lib/adminpanelaz-proxy}}" \
    PROXY_AGENT_PORT="${PROXY_AGENT_PORT:-${WIZ_PROXY_AGENT_PORT:-9101}}" \
    PROXY_AGENT_API_KEY="$api_key" \
    "$ROOT_DIR/scripts/install-proxy-systemd.sh"

  GENERATED_PROXY_KEY="$api_key"
}

ddns_config_quote() {
  local value="$1"
  value="${value//\'/\'\\\'\'}"
  printf "'%s'" "$value"
}

write_ddns_config() {
  local provider="${WIZ_DDNS_PROVIDER:-none}"
  local config_dir="/etc/adminpanelaz"
  local config_file="$config_dir/ddns.env"

  [[ "$provider" != "none" && -n "$provider" ]] || return 0

  mkdir -p "$config_dir"
  chmod 700 "$config_dir"

  local domain=""
  case "$provider" in
    duckdns)
      domain="${WIZ_DDNS_SUBDOMAIN}.duckdns.org"
      ;;
    noip)
      domain="${WIZ_DDNS_HOSTNAME}"
      ;;
  esac

  {
    echo "# AdminPanelAZ DDNS (создан install.sh / env-override)"
    echo "DDNS_PROVIDER=$(ddns_config_quote "$provider")"
    echo "DDNS_DOMAIN=$(ddns_config_quote "$domain")"
    case "$provider" in
      duckdns)
        echo "DDNS_SUBDOMAIN=$(ddns_config_quote "$WIZ_DDNS_SUBDOMAIN")"
        echo "DDNS_TOKEN=$(ddns_config_quote "$WIZ_DDNS_TOKEN")"
        ;;
      noip)
        echo "DDNS_HOSTNAME=$(ddns_config_quote "$WIZ_DDNS_HOSTNAME")"
        echo "DDNS_USERNAME=$(ddns_config_quote "$WIZ_DDNS_USERNAME")"
        echo "DDNS_PASSWORD=$(ddns_config_quote "$WIZ_DDNS_PASSWORD")"
        ;;
    esac
  } >"$config_file"

  chmod 600 "$config_file"
  log "DDNS конфигурация: $config_file ($domain)"
}

# Переустановка снимает таймер, а /etc/adminpanelaz/ddns.env оставляет: без таймера адрес перестал бы обновляться.
restore_ddns_timer() {
  [[ -f "${DDNS_CONFIG:-/etc/adminpanelaz/ddns.env}" ]] || return 0
  if bash "$ROOT_DIR/scripts/ddns-update.sh" install-timer; then
    log "DDNS: прежняя настройка сохранена, таймер включён"
  else
    warn "DDNS: таймер не включён — sudo ./scripts/ddns-update.sh install-timer"
  fi
}

setup_ddns_if_selected() {
  if install_controller_selected && [[ "${WIZ_DDNS_PROVIDER:-none}" == none ]]; then
    restore_ddns_timer
  fi
  if ! wiz_config_active || ! install_controller_selected; then
    return 0
  fi

  local provider="${WIZ_DDNS_PROVIDER:-none}"
  if [[ "$provider" == "none" || -z "$provider" ]]; then
    return 0
  fi

  install_set_step "Настройка DDNS ($provider)"

  log "Настройка DDNS ($provider)..."
  write_ddns_config

  if [[ ! -x "$ROOT_DIR/scripts/ddns-update.sh" ]]; then
    chmod +x "$ROOT_DIR/scripts/ddns-update.sh"
  fi

  if "$ROOT_DIR/scripts/ddns-update.sh" update; then
    log "DDNS: начальное обновление IP выполнено"
  else
    warn "DDNS: не удалось обновить IP — проверьте token/учётные данные и доступ в интернет"
    if [[ "${WIZ_NGINX_MODE:-none}" == "le" || "${WIZ_NGINX_MODE:-none}" == "uvicorn_le" ]]; then
      warn "Let's Encrypt может не выдать сертификат, пока DNS не указывает на этот сервер"
    fi
  fi

  if [[ "${WIZ_DDNS_CONFIGURE_UPDATE:-false}" == "true" ]]; then
    if "$ROOT_DIR/scripts/ddns-update.sh" install-timer; then
      log "DDNS: systemd timer установлен (каждые 5 минут)"
    else
      warn "DDNS: не удалось установить timer — запускайте вручную: sudo ./scripts/ddns-update.sh update"
    fi
  fi
}

setup_nginx_if_selected() {
  if ! wiz_config_active || ! install_controller_selected; then
    return 0
  fi

  local mode="${WIZ_NGINX_MODE:-none}"
  if [[ "$mode" == "none" ]]; then
    return 0
  fi

  # Режим установщика → команда nginx-setup.sh: публикация настраивается одним скриптом.
  local flag soft=false
  case "$mode" in
    http_direct) flag="--http" ;;
    uvicorn_le) flag="--uvicorn-le" soft=true ;;
    uvicorn_custom) flag="--uvicorn-custom" ;;
    uvicorn_selfsigned) flag="--uvicorn-selfsigned" ;;
    le) flag="--nginx-le" soft=true ;;
    selfsigned) flag="--nginx-selfsigned" ;;
    nginx_custom) flag="--nginx-custom" ;;
    *)
      warn "Неизвестный режим публикации: $mode — пропуск"
      return 0
      ;;
  esac

  install_set_step "Настройка публикации HTTPS ($mode)"
  log "Настройка публикации (HTTPS): $mode"

  # shellcheck source=scripts/nginx-common.sh
  source "$ROOT_DIR/scripts/nginx-common.sh"
  nginx_common_init

  local enforce_https="true"
  if [[ "${WIZ_APP_ENV:-$(env_get APP_ENV)}" != "production" ]]; then
    enforce_https="false"
  fi

  # Firewall и перезапуск панели делает установщик, поэтому в nginx-setup.sh они отключены.
  local rc=0
  NGINX_FAIL_SOFT="$soft" \
  NGINX_SKIP_FIREWALL=true \
  SKIP_PANEL_RESTART=true \
  ENFORCE_HTTPS="$enforce_https" \
  ENV_FILE="$ENV_FILE" \
  DOMAIN="${WIZ_NGINX_DOMAIN:-}" \
  EMAIL="${WIZ_NGINX_EMAIL:-}" \
  BACKEND_PORT="${WIZ_BACKEND_PORT:-${BACKEND_PORT:-8000}}" \
  HTTPS_PUBLIC_PORT="${WIZ_HTTPS_PUBLIC_PORT:-443}" \
  HTTP_ACME_PORT="${WIZ_HTTP_ACME_PORT:-80}" \
  SSL_CERT="${WIZ_SSL_CERT:-}" \
  SSL_KEY="${WIZ_SSL_KEY:-}" \
  ACCESS_PATH="${WIZ_ACCESS_PATH:-}" \
  NGINX_SUBPATH_INTEGRATE="${WIZ_NGINX_SUBPATH_INTEGRATE:-false}" \
    "$ROOT_DIR/scripts/nginx-setup.sh" --non-interactive "$flag" || rc=$?

  # 3 — Let's Encrypt не выдан (NGINX_FAIL_SOFT): установка продолжается без HTTPS.
  if [[ "$rc" -eq 3 ]]; then
    warn "Let's Encrypt не выдан (DNS/порт 80). Продолжаем без HTTPS — позже: sudo ./scripts/nginx-setup.sh $flag"
    return 0
  fi
  [[ "$rc" -eq 0 ]] || die "Не удалось настроить публикацию ($mode), код $rc"
}

is_direct_public_http_mode() {
  case "${WIZ_NGINX_MODE:-none}" in
    http_direct) return 0 ;;
    *) return 1 ;;
  esac
}

is_uvicorn_https_mode() {
  case "${WIZ_NGINX_MODE:-none}" in
    uvicorn_le | uvicorn_custom | uvicorn_selfsigned) return 0 ;;
    *) return 1 ;;
  esac
}

is_nginx_https_mode() {
  case "${WIZ_NGINX_MODE:-none}" in
    le | selfsigned | nginx_custom) return 0 ;;
    *) return 1 ;;
  esac
}

restart_services_after_nginx() {
  if [[ "${WIZ_NGINX_MODE:-none}" == "none" ]]; then
    return 0
  fi
  if ! install_controller_selected; then
    return 0
  fi
  if [[ "$WITH_SYSTEMD" == true ]]; then
    setup_systemd
    systemctl restart adminpanelaz 2>/dev/null || warn "Не удалось запустить adminpanelaz (проверьте: systemctl status adminpanelaz)"
  fi
}

setup_firewall_if_selected() {
  if ! wiz_config_active || [[ "${WIZ_CONFIGURE_FIREWALL:-false}" != "true" ]]; then
    return 0
  fi

  install_set_step "Настройка firewall"
  log "Настройка firewall..."
  # shellcheck source=scripts/firewall-setup.sh
  source "$ROOT_DIR/scripts/firewall-setup.sh"

  local has_nginx=false
  local has_node=false
  local has_proxy=false
  local has_controller=false
  local fw_https_port="${WIZ_HTTPS_PUBLIC_PORT:-443}"
  local fw_http_port="${WIZ_HTTP_ACME_PORT:-80}"

  if install_controller_selected; then
    has_controller=true
  fi
  if install_node_selected; then
    has_node=true
  fi
  if install_proxy_selected; then
    has_proxy=true
  fi
  if is_nginx_https_mode; then
    has_nginx=true
  elif is_uvicorn_https_mode; then
    has_nginx=true
    fw_https_port="${WIZ_BACKEND_PORT:-8000}"
    fw_http_port="0"
    # Let's Encrypt проверяет домен по порту 80 при каждом продлении.
    [[ "${WIZ_NGINX_MODE:-}" != uvicorn_le ]] || fw_http_port="80"
  elif is_direct_public_http_mode; then
    has_nginx=true
    fw_https_port="${WIZ_BACKEND_PORT:-8000}"
    fw_http_port="0"
  fi

  local panel_ip="${WIZ_NODE_AGENT_ALLOWED_IPS:-${WIZ_PROXY_AGENT_ALLOWED_IPS:-}}"
  if [[ -z "$panel_ip" ]]; then
    panel_ip="${WIZ_SERVER_ADDRESS:-}"
    panel_ip="${panel_ip#http://}"
    panel_ip="${panel_ip#https://}"
    panel_ip="${panel_ip%%/*}"
    panel_ip="${panel_ip%%:*}"
  else
    panel_ip="${panel_ip%%,*}"
    panel_ip="${panel_ip%%/*}"
  fi

  export FIREWALL_ENABLE_UFW="${WIZ_FIREWALL_ENABLE_UFW:-false}"

  local backend_port="${WIZ_BACKEND_PORT:-8000}"
  if [[ "$has_controller" != true ]]; then
    backend_port="0"
  elif is_uvicorn_https_mode || is_direct_public_http_mode; then
    backend_port="0"
  fi

  local node_port="${WIZ_NODE_AGENT_PORT:-9100}"
  local proxy_port="${WIZ_PROXY_AGENT_PORT:-9101}"

  if [[ "$has_controller" == true ]]; then
    firewall_show_rules_summary "$backend_port" "$node_port" \
      "$fw_https_port" "$fw_http_port" \
      "$has_node" "$has_nginx" "$panel_ip" "$has_proxy" "$proxy_port" || true
  fi

  if [[ "$has_controller" == true ]]; then
    firewall_apply_rules "$backend_port" "$node_port" \
      "$fw_https_port" "$fw_http_port" \
      "$has_node" "$has_nginx" "$panel_ip" "$has_proxy" "$proxy_port" || \
      warn "Не удалось применить правила firewall — см. SECURITY.md"
  elif [[ "$has_node" == true ]]; then
    firewall_apply_rules "0" "$node_port" \
      "$fw_https_port" "$fw_http_port" \
      true false "$panel_ip" false "$proxy_port" || \
      warn "Не удалось применить правила firewall — см. SECURITY.md"
  elif [[ "$has_proxy" == true ]]; then
    firewall_apply_rules "0" "0" \
      "$fw_https_port" "$fw_http_port" \
      false false "$panel_ip" true "$proxy_port" || \
      warn "Не удалось применить правила firewall — см. SECURITY.md"
  fi
}

setup_console_command() {
  install_set_step "Команда adminpanelaz"
  local link rc=0
  link="$(console_command_path)"
  console_command_link "$ROOT_DIR" || rc=$?
  case "$rc" in
    0) log "Консольное меню: sudo adminpanelaz" ;;
    2) warn "$link уже есть и это не ссылка AdminPanelAZ — команда adminpanelaz не установлена. Меню: sudo $ROOT_DIR/scripts/adminpanel-menu.sh" ;;
    *) warn "Не удалось создать $link. Меню: sudo $ROOT_DIR/scripts/adminpanel-menu.sh" ;;
  esac
}

print_post_install() {
  local backend_port="${BACKEND_PORT:-${WIZ_BACKEND_PORT:-8000}}"
  local node_port="${NODE_AGENT_PORT:-${WIZ_NODE_AGENT_PORT:-9100}}"
  local proxy_port="${PROXY_AGENT_PORT:-${WIZ_PROXY_AGENT_PORT:-9101}}"
  local node_key="${1:-${GENERATED_NODE_KEY:-}}"
  local proxy_key="${GENERATED_PROXY_KEY:-}"
  local admin_user="${WIZ_ADMIN_USERNAME:-$(env_get DEFAULT_ADMIN_USERNAME || true)}"
  admin_user="${admin_user:-admin}"
  local admin_pass="${WIZ_ADMIN_PASSWORD:-}"

  echo
  if [[ "$UI_USE_COLOR" == true ]]; then
    print_success "Установка AdminPanelAZ завершена"
  else
    echo "[install] Установка AdminPanelAZ завершена"
  fi
  echo
  ui_summary_title
  ui_summary_row "Каталог проекта" "$ROOT_DIR"
  if [[ -L "$(console_command_path)" ]]; then
    ui_summary_row "Консольное меню" "sudo adminpanelaz"
  fi

  if install_controller_selected; then
    ui_separator
    ui_bold "Учётные данные"
    echo
    ui_summary_row "Логин" "$admin_user"
    if [[ -n "$admin_pass" ]]; then
      ui_summary_row "Пароль" "$admin_pass"
    else
      print_info "Пароль администратора не менялся (задан при прошлой установке)"
    fi
    print_info "Смените пароль при первом входе, если включена принудительная смена"
    echo
    ui_separator
    ui_bold "URL (prod / systemd)"
    echo
    ui_summary_row "UI + API (локально)" "http://127.0.0.1:${backend_port}/"
    ui_summary_row "API docs (локально)" "http://127.0.0.1:${backend_port}/docs"
    print_info "Это локальный адрес (только с этого сервера). Публичный адрес — ниже в блоке «Публикация»."
    ui_summary_row "Конфигурация" "$ENV_FILE"
  fi

  if install_node_selected; then
    ui_summary_row "Node agent env" "$NODE_ENV_FILE"
  fi
  if install_proxy_selected; then
    ui_summary_row "Proxy agent env" "$PROXY_ENV_FILE"
  fi

  ui_summary_row "Логи (локально)" "${ADMINPANELAZ_STATE_DIR:-${WIZ_STATE_DIR:-$ROOT_DIR/.runtime}}/logs/"
  if [[ "$WITH_SYSTEMD" == true ]]; then
    if install_proxy_selected && ! install_controller_selected; then
      ui_summary_row "Логи (systemd)" "/var/lib/adminpanelaz-proxy/logs/"
    else
      ui_summary_row "Логи (systemd)" "/var/lib/adminpanelaz/logs/"
    fi
  fi

  if install_controller_selected; then
    if [[ "${WIZ_DDNS_PROVIDER:-none}" != "none" ]]; then
      local ddns_domain=""
      case "${WIZ_DDNS_PROVIDER}" in
        duckdns) ddns_domain="${WIZ_DDNS_SUBDOMAIN}.duckdns.org" ;;
        noip) ddns_domain="${WIZ_DDNS_HOSTNAME}" ;;
      esac
      echo
      ui_separator
      ui_bold "DDNS (${WIZ_DDNS_PROVIDER})"
      echo
      ui_summary_row "Домен" "$ddns_domain"
      ui_summary_row "Обновление IP" "sudo ./scripts/ddns-update.sh update"
      ui_summary_row "Статус" "sudo ./scripts/ddns-update.sh status"
    else
      echo
      ui_separator
      ui_bold "DDNS"
      echo
      ui_summary_row "Настройка" "в панели: Настройки → Адрес сайта и HTTPS → Динамический DNS"
    fi
    echo
    ui_separator
    ui_bold "Публикация"
    echo
    if [[ "${WIZ_NGINX_MODE:-none}" != "none" && -n "${WIZ_NGINX_DOMAIN:-}" ]]; then
      local pub_https="${WIZ_HTTPS_PUBLIC_PORT:-443}"
      if is_uvicorn_https_mode; then
        pub_https="${WIZ_BACKEND_PORT:-8000}"
      fi
      local url_suffix=""
      if [[ "$pub_https" != "443" ]]; then
        url_suffix=":${pub_https}"
      fi
      local path_sfx="/"
      if is_nginx_https_mode; then
        if declare -F wizard_access_path_url_suffix >/dev/null 2>&1; then
          path_sfx="$(wizard_access_path_url_suffix)"
        else
          local ap
          ap="${WIZ_ACCESS_PATH:-}"
          ap="${ap#/}"
          ap="${ap%/}"
          [[ -n "$ap" ]] && path_sfx="/${ap}/"
        fi
      fi
      if is_uvicorn_https_mode; then
        ui_summary_row "HTTPS (uvicorn)" "https://${WIZ_NGINX_DOMAIN}${url_suffix}/"
      else
        ui_summary_row "HTTPS" "https://${WIZ_NGINX_DOMAIN}${url_suffix}${path_sfx}"
        if [[ -n "${WIZ_ACCESS_PATH:-}" ]]; then
          ui_summary_row "Подпуть" "/${WIZ_ACCESS_PATH#/}"
        fi
        if [[ "${WIZ_NGINX_SUBPATH_INTEGRATE:-false}" == "true" ]]; then
          ui_summary_row "Интеграция vhost" "да"
        fi
      fi
    elif [[ "${WIZ_NGINX_MODE:-none}" == "http_direct" ]]; then
      local pub_ip=""
      if declare -F wizard_public_access_host >/dev/null 2>&1; then
        pub_ip="$(wizard_public_access_host)"
      elif declare -F nginx_server_primary_ip >/dev/null 2>&1; then
        pub_ip="$(nginx_server_primary_ip 2>/dev/null || true)"
      else
        pub_ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
      fi
      pub_ip="${pub_ip:-<IP>}"
      ui_summary_row "HTTP" "http://${pub_ip}:${WIZ_BACKEND_PORT:-8000}/"
      print_info "HTTPS и домен — в панели: Настройки → Адрес сайта и HTTPS"
    elif [[ "$KEEP_PANEL_SETTINGS" == true ]]; then
      print_info "Адрес и HTTPS панели не менялись"
    else
      print_info "Для интернета: sudo ./scripts/nginx-setup.sh или повторно sudo ./install.sh"
    fi
    echo
    ui_separator
    ui_bold "Управление controller"
    echo
    ui_info_box "" \
      "systemctl start adminpanelaz" \
      "systemctl status adminpanelaz" \
      "systemctl restart adminpanelaz" \
      "journalctl -u adminpanelaz -f"
  fi

  if install_node_selected; then
    echo
    ui_separator
    ui_bold "Node agent"
    echo
    ui_info_box "" \
      "systemctl start adminpanelaz-node" \
      "systemctl status adminpanelaz-node" \
      "journalctl -u adminpanelaz-node -f" \
      "Порт: ${node_port}"
  fi

  if install_proxy_selected; then
    echo
    ui_separator
    ui_bold "Proxy agent (RU)"
    echo
    ui_info_box "" \
      "systemctl start adminpanelaz-proxy" \
      "systemctl status adminpanelaz-proxy" \
      "journalctl -u adminpanelaz-proxy -f" \
      "Порт: ${proxy_port}" \
      "proxy.sh панель не ставит — AntiZapret на этом хосте вручную" \
      "В панели: Модули → Прокси-узлы → Узлы → тип Прокси"
  fi

  if [[ -n "$node_key" ]]; then
    echo
    ui_separator
    ui_bold "NODE_AGENT_API_KEY (сохраните!)"
    echo
    if [[ "$UI_USE_COLOR" == true ]]; then
      echo "  $(ui_yellow "$node_key")"
    else
      echo "  $node_key"
    fi
  fi

  if [[ -n "$proxy_key" ]]; then
    echo
    ui_separator
    ui_bold "PROXY_AGENT_API_KEY (сохраните!)"
    echo
    if [[ "$UI_USE_COLOR" == true ]]; then
      echo "  $(ui_yellow "$proxy_key")"
    else
      echo "  $proxy_key"
    fi
    print_info "Укажите этот ключ и порт ${proxy_port} при добавлении прокси-узла в панели"
  fi

  if [[ "$WIZARD_RAN" == true ]]; then
    echo
    ui_separator
    ui_bold "Firewall"
    echo
    if [[ "${WIZ_CONFIGURE_FIREWALL:-false}" == true ]]; then
      ui_info_box "" \
        "Правила применены (backend ${backend_port}/tcp закрыт с интернета;" \
        "HTTPS ${WIZ_HTTPS_PUBLIC_PORT:-443}, HTTP ${WIZ_HTTP_ACME_PORT:-80} открыты при Nginx)." \
        "Подробнее: SECURITY.md"
    else
      ui_info_box "Рекомендации" \
        "Backend ${backend_port}/tcp — только localhost (127.0.0.1)" \
        "Node agent ${node_port}/tcp — только IP панели" \
        "Proxy agent ${proxy_port}/tcp — только IP панели (если proxy_agent)" \
        "Наружу — HTTPS ${WIZ_HTTPS_PUBLIC_PORT:-443} (и HTTP ${WIZ_HTTP_ACME_PORT:-80} для ACME)" \
        "Подробнее: SECURITY.md"
    fi
  fi

  echo
  ui_separator
  ui_bold "Следующий шаг"
  echo
  if [[ "$WITH_SYSTEMD" == true ]]; then
    if install_controller_selected; then
      print_info "systemctl start adminpanelaz"
    fi
    if install_node_selected; then
      print_info "systemctl start adminpanelaz-node"
    fi
    if install_proxy_selected; then
      print_info "systemctl start adminpanelaz-proxy"
    fi
  else
    local -a next_steps=("cd $ROOT_DIR")
    if install_controller_selected; then
      next_steps+=("sudo ./install.sh --with-systemd   # установить и запустить unit")
    fi
    if install_node_selected; then
      next_steps+=("sudo systemctl start adminpanelaz-node")
    fi
    if install_proxy_selected; then
      next_steps+=("sudo systemctl start adminpanelaz-proxy")
    fi
    ui_info_box "Запуск через systemd" "${next_steps[@]}"
  fi
  echo
}

main() {
  local original_argc=$#
  parse_args "$@"
  validate_install_flags
  require_root "$@"
  if [[ "$UPDATE_REQUESTED" == true ]]; then
    run_update_action
  fi

  if [[ "$ACTION" != "uninstall" && "$ACTION" != "purge-all" ]]; then
    install_set_step "Проверка reboot после обновлений"
    check_reboot_required
  fi

  if [[ "$ACTION" == "uninstall" ]]; then
    run_uninstall_action
    exit 0
  fi

  if [[ "$ACTION" == "purge-all" ]]; then
    run_full_purge_action
    exit 0
  fi

  if [[ "$ACTION" == "reinstall" ]]; then
    run_reinstall_action
    exit 0
  fi

  if [[ "$ACTION" == "install" ]]; then
    require_tty_or_explicit_intent
  fi

  if [[ "$original_argc" -eq 0 && -t 0 && "$NON_INTERACTIVE" != true ]]; then
    show_main_menu
  fi

  run_install_flow
}

run_install_flow() {
  install_set_step "Проверка ОС и каталога проекта"
  check_os
  resolve_project_dir
  install_set_step "Мастер установки"
  run_wizard_if_needed
  check_antizapret
  install_set_step "Проверка доступности портов"
  install_preflight_ports
  [[ "$REINSTALL_PREPARED" == true ]] || install_system_deps
  ensure_executable_scripts
  # setup_env применяет сценарий через Python-модули панели и их зависимости.
  [[ "$REINSTALL_PREPARED" == true ]] || setup_backend
  local capture_openvpn=false
  if [[ "$REINSTALL_PREPARED" != true && ! -e "$ENV_FILE" && ! -e "$NODE_ENV_FILE" \
        && ! -e "$BACKEND_DIR/data/adminpanel.db" ]] && { install_controller_selected || install_node_selected; }; then
    capture_openvpn=true
  fi
  setup_env
  setup_node_env
  setup_proxy_env
  seed_admin_user_from_env
  seed_wizard_db_settings
  sync_scenario_db_settings
  [[ "$REINSTALL_PREPARED" == true ]] || setup_frontend
  setup_runtime_dirs
  if [[ "$capture_openvpn" == true ]]; then
    (cd "$BACKEND_DIR" && "$VENV_DIR/bin/python" -m app.services.openvpn_install) \
      || warn "Не удалось сохранить исходные настройки OpenVPN. Панель отметит первое чтение отдельно."
  fi

  if install_controller_selected; then
    log "Примечание: backend запускается с правами root для интеграции с AntiZapret (client.sh, wg, systemctl)."
  fi

  if [[ "$WITH_SYSTEMD" == true ]]; then
    setup_systemd
    # При публикации .env меняется позже — панель перезапускает restart_services_after_nginx.
    if install_controller_selected && [[ "${WIZ_NGINX_MODE:-none}" == "none" ]]; then
      systemctl restart adminpanelaz 2>/dev/null || warn "Не удалось запустить adminpanelaz (проверьте: systemctl status adminpanelaz)"
    fi
  fi

  setup_ddns_if_selected
  disable_openvpn_backup_tcp_if_port_conflict
  setup_nginx_if_selected
  restart_services_after_nginx
  setup_firewall_if_selected

  if install_node_selected; then
    if [[ "$WITH_SYSTEMD" == true ]]; then
      setup_node_agent_systemd
      systemctl restart adminpanelaz-node 2>/dev/null || warn "Не удалось запустить adminpanelaz-node"
    fi
  fi

  if install_proxy_selected; then
    if [[ "$WITH_SYSTEMD" == true ]]; then
      setup_proxy_agent_systemd
      systemctl restart adminpanelaz-proxy 2>/dev/null || warn "Не удалось запустить adminpanelaz-proxy"
    else
      setup_proxy_agent_systemd
      warn "Unit установлен, но не запущен: sudo systemctl start adminpanelaz-proxy"
    fi
  fi

  if install_controller_selected && [[ "$WITH_SYSTEMD" == true ]]; then
    install_set_step "Проверка запуска backend"
    verify_controller_running
  fi

  setup_console_command
  rm -f "$(reinstall_pending_file)"
  install_set_step "завершение"
  print_post_install "$GENERATED_NODE_KEY"
}

main "$@"
