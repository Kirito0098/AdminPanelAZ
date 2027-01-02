#!/usr/bin/env bash
# Восстановление nginx для AdminPanelAZ после сбоя сторонних скриптов
# (например uninstall StatusOpenVPN, который ломает или оставляет мёртвый vhost).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/backend/.env}"
SERVICE_NAME="${SERVICE_NAME:-adminpanelaz}"
NON_INTERACTIVE="${NON_INTERACTIVE:-false}"
DOMAIN_OVERRIDE="${DOMAIN:-}"
DROP_FOREIGN_VHOSTS="${DROP_FOREIGN_VHOSTS:-false}"

# shellcheck source=scripts/nginx-common.sh
source "$ROOT_DIR/scripts/nginx-common.sh"
nginx_common_init

usage() {
  cat <<'EOF'
Использование: sudo ./scripts/nginx-repair.sh [опции]

Восстанавливает nginx для AdminPanelAZ по настройкам backend/.env.
Удаляет сломанные vhost'ы домена (в т.ч. остатки StatusOpenVPN) и snippet-include.

Опции:
  --non-interactive      Не спрашивать домен (нужен DOMAIN в .env или переменная DOMAIN=)
  --no-panel-restart     Не перезапускать adminpanelaz после применения
  --drop-foreign-vhosts  Удалить чужие vhost'ы домена: панель займёт весь домен
  --help                 Справка

Переменные окружения:
  DOMAIN              Переопределить домен из .env
  ENV_FILE            Путь к .env (по умолчанию backend/.env)
  SKIP_PANEL_RESTART  true — не перезапускать панель

Пример:
  sudo ./scripts/nginx-repair.sh
  sudo DOMAIN=panel.example.com ./scripts/nginx-repair.sh --non-interactive
EOF
}

nginx_repair_lock_publication() {
  local units="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}" state="${ADMINPANELAZ_STATE_DIR:-}" dir
  if [[ -z "$state" && -f "$units/adminpanelaz.service" ]]; then
    state="$(sed -n 's/^Environment=ADMINPANELAZ_STATE_DIR=//p' "$units/adminpanelaz.service" | head -1)"
  fi
  dir="${state:-/var/lib/adminpanelaz}/publication"
  # Без установленной службы и журнала сохраняем прежний автономный режим ремонта.
  [[ -e "$units/adminpanelaz-publication.service" || -d "$dir" ]] || return 0
  [[ "$dir" == /* && ! -L "$dir" && ! -L "$dir/lock" ]] || nginx_die "Неверный каталог журнала публикации"
  (umask 077; mkdir -p "$dir")
  # Один flock с publication_watchdog.locked(), до выхода из скрипта, включая откат по EXIT.
  exec 9>>"$dir/lock"
  flock -n 9 || nginx_die "Идёт публикация или ремонт панели"
  [[ ! -e "$dir/pending.json" ]] || nginx_die "Сначала завершите публикацию панели (служба adminpanelaz-publication)"
}

warn_if_domain_is_az_vpn_host() {
  local msg=""
  if ! msg="$(nginx_az_vpn_host_conflict_message "${1:-}")"; then
    nginx_warn "$msg"
  fi
}

load_panel_publish_settings() {
  BACKEND_PORT="$(nginx_env_get BACKEND_PORT)"
  BACKEND_PORT="${BACKEND_PORT:-8000}"
  HTTPS_PUBLIC_PORT="$(nginx_env_get HTTPS_PUBLIC_PORT)"
  HTTP_ACME_PORT="$(nginx_env_get HTTP_ACME_PORT)"
  HTTPS_PUBLIC_PORT="${HTTPS_PUBLIC_PORT:-443}"
  HTTP_ACME_PORT="${HTTP_ACME_PORT:-80}"
  ACCESS_PATH="$(nginx_env_get ACCESS_PATH)"
  PUBLISH_MODE="$(nginx_env_get PUBLISH_MODE)"

  if [[ -n "$DOMAIN_OVERRIDE" ]]; then
    DOMAIN="$DOMAIN_OVERRIDE"
  else
    DOMAIN="$(nginx_env_get DOMAIN)"
  fi

  nginx_validate_port "$BACKEND_PORT" "BACKEND_PORT"
  nginx_validate_port "$HTTPS_PUBLIC_PORT" "HTTPS_PUBLIC_PORT"
  nginx_validate_port "$HTTP_ACME_PORT" "HTTP_ACME_PORT"
  [[ "$HTTPS_PUBLIC_PORT" != "$BACKEND_PORT" ]] || nginx_die "HTTPS_PUBLIC_PORT совпадает с BACKEND_PORT"
}

prompt_domain_if_needed() {
  if [[ -n "$DOMAIN" ]]; then
    # Панель без домена хранит здесь IP сервера, как и при публикации.
    nginx_is_safe_host "$DOMAIN" || nginx_die "Неверный DOMAIN в ${ENV_FILE}: ${DOMAIN}"
    # Уже сохранённый DOMAIN: только предупреждение — иначе repair не сможет починить доступ.
    warn_if_domain_is_az_vpn_host "$DOMAIN"
    return 0
  fi
  if nginx_is_non_interactive; then
    nginx_die "DOMAIN не задан в ${ENV_FILE}. Укажите домен или запустите без --non-interactive."
  fi
  while true; do
    local conflict_msg=""
    read -r -p "Домен панели (например, panel.example.com): " DOMAIN
    if ! nginx_is_valid_domain "$DOMAIN"; then
      echo "Неверный формат домена."
      continue
    fi
    if ! conflict_msg="$(nginx_az_vpn_host_conflict_message "$DOMAIN")"; then
      echo "$conflict_msg"
      continue
    fi
    return 0
  done
}

print_access_url() {
  local path_suffix
  path_suffix="$(nginx_access_path_suffix "$(nginx_normalize_access_path "${ACCESS_PATH:-}")")"
  if [[ "$HTTPS_PUBLIC_PORT" == "443" ]]; then
    nginx_log "Панель: https://${DOMAIN}${path_suffix}"
  else
    nginx_log "Панель: https://${DOMAIN}:${HTTPS_PUBLIC_PORT}${path_suffix}"
  fi
}

verify_panel_health() {
  local path_prefix health_path code port_suffix=""
  path_prefix="$(nginx_normalize_access_path "${ACCESS_PATH:-}")"
  health_path="${path_prefix}/api/health"
  [[ "$HTTPS_PUBLIC_PORT" == "443" ]] || port_suffix=":${HTTPS_PUBLIC_PORT}"
  # Без SNI (https://127.0.0.1) TLS отклоняет default-deny (ssl_reject_handshake): SNI и Host — домен панели.
  code="$(curl -sk --max-time 10 -o /dev/null -w '%{http_code}' \
    --resolve "${DOMAIN}:${HTTPS_PUBLIC_PORT}:127.0.0.1" \
    "https://${DOMAIN}${port_suffix}${health_path}" 2>/dev/null)" || code="000"
  if [[ "$code" == "200" ]]; then
    nginx_log "Проверка через nginx: OK (HTTP ${code} на https://${DOMAIN}${port_suffix}${health_path})"
    return 0
  fi
  # ENFORCE_HTTPS: без X-Forwarded-Proto: https uvicorn отвечает 308 на голый HTTP.
  code="$(curl -s --max-time 10 -o /dev/null -w '%{http_code}' -H 'X-Forwarded-Proto: https' \
    "http://127.0.0.1:${BACKEND_PORT}${health_path}" 2>/dev/null)" || code="000"
  if [[ "$code" == "200" ]]; then
    nginx_log "Проверка uvicorn: OK (HTTP ${code} на 127.0.0.1:${BACKEND_PORT}${health_path})"
    return 0
  fi
  nginx_warn "Health-check не прошёл (nginx/uvicorn: HTTP ${code}) — проверьте: systemctl status ${SERVICE_NAME}"
  return 0
}

nginx_repair_apply_publish_mode() {
  case "${PUBLISH_MODE:-}" in
    nginx_le|nginx_selfsigned|nginx_custom|"") nginx_set_publish_mode "${PUBLISH_MODE:-nginx_le}" ;;
    *) nginx_warn "PUBLISH_MODE=${PUBLISH_MODE} — .env обновлён только для nginx reverse proxy" ;;
  esac
}

repair_nginx_for_panel() {
  local domain="$1"
  local access_path
  access_path="$(nginx_normalize_access_path "${ACCESS_PATH:-}")"

  nginx_log "Домен: ${domain}"
  nginx_log "Порт приложения: ${BACKEND_PORT}"
  if [[ -n "$access_path" ]]; then
    nginx_log "Подпуть ACCESS_PATH: ${access_path}"
  else
    nginx_log "Подпуть ACCESS_PATH: корень домена"
  fi

  nginx_ensure_nginx || nginx_die "Не удалось установить nginx"

  ACCESS_PATH="$access_path"
  export ACCESS_PATH

  # Панель подпутём на общем домене: чужой vhost и есть рабочий сайт пользователя.
  # Встраиваем snippet панели в него, как при публикации; удаление — только явным флагом.
  # Подпутём панель уже опубликована, поэтому include ставится без NGINX_SUBPATH_INTEGRATE
  # (панель запускает repair без него) — иначе восстановление убрало бы include и панель пропала бы.
  if [[ -n "$access_path" ]] && [[ "$DROP_FOREIGN_VHOSTS" != "true" ]] \
    && nginx_has_foreign_vhost_for_domain "$domain"; then
    nginx_log "Домен занят чужим сайтом: панель встраивается подпутём ${access_path}, чужой vhost не трогаем"
    NGINX_SUBPATH_INTEGRATE=true nginx_finalize_nginx_site "$domain" "$BACKEND_PORT" \
      || nginx_die "Не удалось встроить snippet панели в vhost ${domain}"
    nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
    nginx_repair_apply_publish_mode
    nginx_log "Nginx восстановлен (подпуть ${access_path})."
    print_access_url
    return 0
  fi

  # До удаления: в nginx_custom путь к сертификату записан только в самом сайте панели.
  nginx_resolve_panel_ssl_cert_paths "$domain" || nginx_die \
    "Не найден SSL-сертификат для ${domain}. Проверьте Let's Encrypt (/etc/letsencrypt/live/${domain}/) или SSL_CERT/SSL_KEY в ${ENV_FILE}. Сайты nginx не изменены"

  nginx_cleanup_subpath_snippets_for_domain "$domain"
  nginx_remove_all_vhosts_for_domain "$domain"

  nginx_log "Установка выделенного vhost AdminPanelAZ…"
  nginx_install_dedicated_panel_vhost \
    "$domain" "$BACKEND_PORT" "$NGINX_SSL_CERT" "$NGINX_SSL_KEY" \
    "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT" \
    || nginx_install_txn_abort "Не удалось установить vhost панели ${domain}"

  nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"

  nginx_repair_apply_publish_mode

  nginx_log "Nginx восстановлен."
  print_access_url
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --non-interactive) NON_INTERACTIVE=true ;;
    --no-panel-restart) SKIP_PANEL_RESTART=true ;;
    --drop-foreign-vhosts) DROP_FOREIGN_VHOSTS=true ;;
    --help|-h) usage; exit 0 ;;
    *) nginx_die "Неизвестный аргумент: $1 (см. --help)" ;;
  esac
  shift
done

nginx_require_root
[[ -f "$ENV_FILE" ]] || nginx_die "Не найден файл настроек: ${ENV_FILE}"
nginx_repair_lock_publication

nginx_log "Восстановление nginx для AdminPanelAZ"
nginx_log "Настройки: ${ENV_FILE}"

load_panel_publish_settings
prompt_domain_if_needed

# Обрыв между удалением старых сайтов и установкой нового возвращает старые; после фиксации — ничего не делает.
trap nginx_install_txn_rollback EXIT
repair_nginx_for_panel "$DOMAIN"
nginx_restart_panel_if_needed
verify_panel_health

nginx_log "Готово. Бэкапы старых конфигов: /etc/nginx/backups/"
