#!/usr/bin/env bash
# Утилита публикации AdminPanelAZ: HTTP / Nginx / SSL (не установщик — первичная установка: ./install.sh)
# По образцу AdminAntizapret script_sh/ssl_setup.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/backend/.env}"
SERVICE_NAME="${SERVICE_NAME:-adminpanelaz}"
DEFAULT_PORT="${DEFAULT_PORT:-8000}"
HTTPS_PUBLIC_PORT="${HTTPS_PUBLIC_PORT:-443}"
HTTP_ACME_PORT="${HTTP_ACME_PORT:-80}"
NON_INTERACTIVE="${NON_INTERACTIVE:-false}"

# shellcheck source=scripts/nginx-common.sh
source "$ROOT_DIR/scripts/nginx-common.sh"
nginx_common_init
# До любых изменений: публикация перезаписывает DOMAIN в .env.
NGINX_PREVIOUS_DOMAIN="${NGINX_PREVIOUS_DOMAIN:-$(nginx_env_get DOMAIN)}"

usage() {
  cat <<'EOF'
Использование: sudo ./scripts/nginx-setup.sh [команда]

Команды:
  (без аргументов)   Интерактивный мастер HTTP / Nginx / SSL
  --http             Только HTTP, uvicorn на 0.0.0.0 (без nginx)
  --nginx-le         Nginx + Let's Encrypt (нужен DOMAIN, опционально EMAIL)
  --nginx-selfsigned Nginx + самоподписанный сертификат
  --nginx-custom     Nginx + собственные сертификаты (SSL_CERT, SSL_KEY)
  --uvicorn-le       HTTPS на uvicorn + Let's Encrypt (без nginx)
  --uvicorn-selfsigned HTTPS на uvicorn + самоподписанный сертификат
  --uvicorn-custom   HTTPS на uvicorn + собственные сертификаты (SSL_CERT, SSL_KEY)
  --change           Сменить режим публикации (интерактивно)
  --non-interactive  Не запрашивать ввод (для вызова из панели / background task)
  --help             Справка

Переменные окружения (для неинтерактивного режима):
  DOMAIN             Доменное имя
  EMAIL              Email для Let's Encrypt
  BACKEND_PORT       Порт uvicorn (по умолчанию 8000)
  HTTPS_PUBLIC_PORT  Публичный HTTPS-порт панели (nginx, по умолчанию 443)
  HTTP_ACME_PORT     Публичный HTTP-порт (ACME/редирект, по умолчанию 80)
  SSL_CERT           Путь к сертификату (для --nginx-custom / --uvicorn-custom)
  SSL_KEY            Путь к приватному ключу (для --nginx-custom / --uvicorn-custom)
  ACCESS_PATH        Подпуть на домене (например /panel) для публикации на общем домене
  NGINX_SUBPATH_INTEGRATE  true — автоматически добавить include snippet в vhost домена
  ENFORCE_HTTPS      false — не включать редирект на HTTPS (uvicorn-режимы)
  NGINX_SKIP_FIREWALL true — не менять firewall (вызывающий применяет правила сам)
  NON_INTERACTIVE    true — пропускать prompts при заданных env
EOF
}

require_safe_domain() {
  nginx_is_safe_host "$1" || nginx_die "Неверный формат домена: ${1//$'\n'/\\n}"
}

require_safe_ssl_paths() {
  local path
  for path in "$@"; do
    nginx_is_safe_file_path "$path" || nginx_die "Недопустимый путь сертификата: ${path//$'\n'/\\n}"
  done
}

resolve_public_ports() {
  if nginx_is_non_interactive; then
    nginx_validate_port "$BACKEND_PORT" "BACKEND_PORT"
    nginx_validate_port "$HTTPS_PUBLIC_PORT" "HTTPS_PUBLIC_PORT"
    nginx_validate_port "$HTTP_ACME_PORT" "HTTP_ACME_PORT"
    [[ "$HTTPS_PUBLIC_PORT" != "$BACKEND_PORT" ]] || nginx_die "HTTPS_PUBLIC_PORT совпадает с BACKEND_PORT"
    [[ "$HTTP_ACME_PORT" != "$BACKEND_PORT" && "$HTTP_ACME_PORT" != "$HTTPS_PUBLIC_PORT" ]] \
      || nginx_die "HTTP_ACME_PORT конфликтует с другими портами"
    return 0
  fi
  prompt_public_ports
}

prompt_public_ports() {
  local https_default="${HTTPS_PUBLIC_PORT:-443}"
  local http_default="${HTTP_ACME_PORT:-80}"
  while true; do
    local reply=""
    read -r -p "Публичный HTTPS-порт панели (nginx, 1-65535) [$https_default]: " reply
    reply="${reply:-$https_default}"
    if [[ "$reply" =~ ^[0-9]+$ ]] && ((reply >= 1 && reply <= 65535)) && [[ "$reply" != "$BACKEND_PORT" ]]; then
      HTTPS_PUBLIC_PORT="$reply"
      break
    fi
    echo "Некорректный порт или совпадает с backend."
  done
  while true; do
    local reply=""
    read -r -p "Публичный HTTP-порт (ACME/редирект) [$http_default]: " reply
    reply="${reply:-$http_default}"
    if [[ "$reply" =~ ^[0-9]+$ ]] && ((reply >= 1 && reply <= 65535)) \
      && [[ "$reply" != "$BACKEND_PORT" ]] && [[ "$reply" != "$HTTPS_PUBLIC_PORT" ]]; then
      HTTP_ACME_PORT="$reply"
      return 0
    fi
    echo "Некорректный порт или конфликт с другими портами."
  done
}

resolve_backend_port() {
  if [[ -n "${BACKEND_PORT:-}" ]]; then
    nginx_validate_port "$BACKEND_PORT" "BACKEND_PORT"
    return 0
  fi
  if nginx_is_non_interactive; then
    BACKEND_PORT="$(nginx_env_get BACKEND_PORT)"
    BACKEND_PORT="${BACKEND_PORT:-$DEFAULT_PORT}"
    nginx_validate_port "$BACKEND_PORT" "BACKEND_PORT"
    return 0
  fi
  prompt_port
}

prompt_port() {
  local current
  current="$(nginx_env_get BACKEND_PORT)"
  current="${current:-$DEFAULT_PORT}"
  while true; do
    local reply=""
    read -r -p "Порт uvicorn (1-65535) [$current]: " reply
    reply="${reply:-$current}"
    if [[ "$reply" =~ ^[0-9]+$ ]] && ((reply >= 1 && reply <= 65535)); then
      BACKEND_PORT="$reply"
      return 0
    fi
    echo "Некорректный порт."
  done
}

resolve_domain() {
  local required="${1:-false}"
  if [[ -n "${DOMAIN:-}" ]]; then
    nginx_validate_domain "$DOMAIN"
    nginx_assert_domain_not_az_vpn_host "$DOMAIN"
    return 0
  fi
  if [[ "$required" == "true" ]] && nginx_is_non_interactive; then
    nginx_die "DOMAIN обязателен в неинтерактивном режиме"
  fi
  if nginx_is_non_interactive; then
    DOMAIN="$(hostname -f 2>/dev/null || hostname)"
    [[ -n "$DOMAIN" ]] || nginx_die "DOMAIN не задан и hostname пуст"
    nginx_validate_domain "$DOMAIN"
    nginx_assert_domain_not_az_vpn_host "$DOMAIN"
    return 0
  fi
  prompt_domain
}

prompt_domain() {
  while true; do
    local conflict_msg=""
    read -r -p "Доменное имя (например, panel.example.com): " DOMAIN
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

nginx_apply_publish_firewall_for_mode() {
  local mode="$1"
  local backend_port="$2"
  local https_port="${3:-443}"
  local http_port="${4:-80}"
  # Установщик применяет firewall своим шагом (setup_firewall_if_selected) — дублировать не нужно.
  [[ "${NGINX_SKIP_FIREWALL:-false}" == "true" ]] && return 0
  # shellcheck source=scripts/firewall-setup.sh
  source "$ROOT_DIR/scripts/firewall-setup.sh"
  firewall_apply_publish_mode "$mode" "$backend_port" "$https_port" "$http_port" || {
    [[ -z "${APAZ_PUBLISH_JOURNAL:-}" ]] || nginx_die "Не удалось обновить firewall"
    nginx_warn "Не удалось обновить firewall — откройте порты вручную"
  }
}

nginx_log_access_url() {
  local mode="$1"
  local domain="$2"
  local port="$3"
  local path_suffix
  path_suffix="$(nginx_access_path_suffix "$(nginx_normalize_access_path "${ACCESS_PATH:-}")")"
  case "$mode" in
    nginx_*)
      if [[ "$port" == "443" ]]; then
        nginx_log "ACCESS_URL=https://${domain}${path_suffix}"
      else
        nginx_log "ACCESS_URL=https://${domain}:${port}${path_suffix}"
      fi
      ;;
    uvicorn_*|http_direct)
      if [[ "$mode" == http_direct ]]; then
        if [[ -n "$domain" ]]; then
          nginx_log "ACCESS_URL=http://${domain}:${port}${path_suffix}"
        else
          nginx_log "ACCESS_URL=http://<сервер>:${port}${path_suffix}"
        fi
      elif [[ "$port" == "443" ]]; then
        nginx_log "ACCESS_URL=https://${domain}${path_suffix}"
      else
        nginx_log "ACCESS_URL=https://${domain}:${port}${path_suffix}"
      fi
      ;;
  esac
}

nginx_finalize_nginx_mode() {
  local mode="$1"
  local domain="$2"
  # Прежний адрес снимается, только когда новый уже работает.
  nginx_retire_previous_site "$NGINX_PREVIOUS_DOMAIN" "$domain"
  nginx_set_publish_mode "$mode"
  nginx_apply_publish_firewall_for_mode "$mode" "$BACKEND_PORT" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
  nginx_log_access_url "$mode" "$domain" "$HTTPS_PUBLIC_PORT"
}

nginx_finalize_uvicorn_mode() {
  local mode="$1"
  local domain="$2"
  local port="$3"
  nginx_set_publish_mode "$mode"
  nginx_disable_for_direct_publish "$domain"
  nginx_apply_publish_firewall_for_mode "$mode" "$port" "$port" "0"
  nginx_log_access_url "$mode" "$domain" "$port"
}

setup_http_direct() {
  resolve_backend_port
  # Домен — до nginx_apply_direct_http_env: она удаляет DOMAIN из .env, и vhost остался бы живым.
  local domain="${DOMAIN:-$NGINX_PREVIOUS_DOMAIN}"
  nginx_apply_direct_http_env "$BACKEND_PORT"
  nginx_disable_for_direct_publish "$domain"
  nginx_apply_publish_firewall_for_mode "http_direct" "$BACKEND_PORT" "0" "0"
  nginx_log_access_url "http_direct" "$domain" "$BACKEND_PORT"
  nginx_log "HTTP без nginx: http://<сервер>:${BACKEND_PORT}/"
  nginx_restart_panel_if_needed
}

resolve_access_path() {
  if nginx_is_non_interactive; then
    if [[ -v ACCESS_PATH ]]; then
      ACCESS_PATH="$(nginx_normalize_access_path "$ACCESS_PATH")"
    else
      ACCESS_PATH="$(nginx_normalize_access_path "$(nginx_env_get ACCESS_PATH)")"
    fi
    return 0
  fi
  if [[ -n "${ACCESS_PATH:-}" ]]; then
    ACCESS_PATH="$(nginx_normalize_access_path "$ACCESS_PATH")"
    return 0
  fi
  local reply=""
  read -r -p "Путь доступа на домене (ENTER — корень /, например /panel): " reply
  ACCESS_PATH="$(nginx_normalize_access_path "$reply")"
}

setup_nginx_letsencrypt() {
  resolve_domain true
  local domain="$DOMAIN"
  local email="${EMAIL:-}"
  if [[ -z "${email:-}" ]] && ! nginx_is_non_interactive; then
    read -r -p "Email для Let's Encrypt (ENTER — пропустить): " email
  fi
  resolve_backend_port
  resolve_public_ports
  resolve_access_path

  nginx_ensure_nginx || nginx_die "Не удалось установить nginx"
  # NGINX_FAIL_SOFT=true (установщик): сертификат не выдан — код 3, установка продолжается без HTTPS.
  if ! nginx_obtain_letsencrypt_cert "$domain" "$email"; then
    exit 3
  fi

  local cert key
  cert="$(nginx_letsencrypt_dir)/live/${domain}/fullchain.pem"
  key="$(nginx_letsencrypt_dir)/live/${domain}/privkey.pem"
  local conf
  if nginx_finalize_nginx_site "$domain" "$BACKEND_PORT"; then
    nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
  else
    conf="$(nginx_render_template \
      "$NGINX_TEMPLATE_DIR/adminpanelaz.conf.template" \
      "$domain" "$BACKEND_PORT" "$cert" "$key" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT")" \
      || nginx_die "Не удалось сформировать конфигурацию nginx"
    nginx_install_site "$conf" "$domain"
    nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
  fi

  systemctl enable --now snap.certbot.renew.timer 2>/dev/null || \
    systemctl enable --now certbot.timer 2>/dev/null || true

  if [[ "$HTTPS_PUBLIC_PORT" == "443" ]]; then
    nginx_log "Nginx + Let's Encrypt настроен: https://${domain}/"
  else
    nginx_log "Nginx + Let's Encrypt настроен: https://${domain}:${HTTPS_PUBLIC_PORT}/"
  fi
  nginx_finalize_nginx_mode "nginx_le" "$domain"
  nginx_le_align_renewal "$domain" webroot
  nginx_restart_panel_if_needed
}

setup_nginx_selfsigned() {
  local domain
  domain="$(nginx_resolve_selfsigned_cn)"
  [[ -n "$domain" ]] || nginx_die "Не удалось определить CN для самоподписанного сертификата"
  require_safe_domain "$domain"
  resolve_backend_port
  resolve_public_ports
  resolve_access_path
  nginx_ensure_nginx || nginx_die "Не удалось установить nginx"

  mkdir -p "$(dirname "$NGINX_SELF_SIGNED_KEY")"
  if [[ ! -f "$NGINX_SELF_SIGNED_CERT" ]]; then
    nginx_publish_record contents "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY"
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
      -keyout "$NGINX_SELF_SIGNED_KEY" \
      -out "$NGINX_SELF_SIGNED_CERT" \
      -subj "/CN=${domain}" >/dev/null 2>&1
  fi

  local conf
  if nginx_finalize_nginx_site "$domain" "$BACKEND_PORT"; then
    nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
  else
    conf="$(nginx_render_template \
      "$NGINX_TEMPLATE_DIR/adminpanelaz.conf.template" \
      "$domain" "$BACKEND_PORT" "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY" \
      "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT")" \
      || nginx_die "Не удалось сформировать конфигурацию nginx"
    nginx_install_site "$conf" "$domain"
    nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
  fi
  if [[ "$HTTPS_PUBLIC_PORT" == "443" ]]; then
    nginx_log "Nginx + самоподписанный SSL: https://${domain}/"
  else
    nginx_log "Nginx + самоподписанный SSL: https://${domain}:${HTTPS_PUBLIC_PORT}/"
  fi
  nginx_finalize_nginx_mode "nginx_selfsigned" "$domain"
  nginx_restart_panel_if_needed
}

setup_nginx_custom_certs() {
  local domain="${DOMAIN:-}"
  local cert_path="${SSL_CERT:-}"
  local key_path="${SSL_KEY:-}"

  if [[ -z "$domain" ]]; then
    resolve_domain true
    domain="$DOMAIN"
  fi
  require_safe_domain "$domain"
  if [[ -z "$cert_path" ]]; then
    if nginx_resolve_existing_ssl_paths "$domain"; then
      cert_path="$SSL_CERT"
      key_path="$SSL_KEY"
      nginx_log "Используются найденные сертификаты: $cert_path"
    elif nginx_is_non_interactive; then
      nginx_die "SSL_CERT обязателен в неинтерактивном режиме (укажите пути или DOMAIN с Let's Encrypt)"
    else
      read -r -p "Путь к сертификату (.crt/.pem): " cert_path
    fi
  fi
  if [[ -z "$key_path" ]]; then
    if [[ -n "${SSL_KEY:-}" ]]; then
      key_path="$SSL_KEY"
    elif nginx_is_non_interactive; then
      nginx_die "SSL_KEY обязателен в неинтерактивном режиме"
    else
      read -r -p "Путь к приватному ключу (.key): " key_path
    fi
  fi
  require_safe_ssl_paths "$cert_path" "$key_path"
  [[ -f "$cert_path" && -f "$key_path" ]] || nginx_die "Файлы сертификата не найдены"
  resolve_backend_port
  resolve_public_ports
  resolve_access_path
  nginx_ensure_nginx || nginx_die "Не удалось установить nginx"

  local conf
  if nginx_finalize_nginx_site "$domain" "$BACKEND_PORT"; then
    nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
  else
    conf="$(nginx_render_template \
      "$NGINX_TEMPLATE_DIR/adminpanelaz.conf.template" \
      "$domain" "$BACKEND_PORT" "$cert_path" "$key_path" \
      "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT")" \
      || nginx_die "Не удалось сформировать конфигурацию nginx"
    nginx_install_site "$conf" "$domain"
    nginx_apply_behind_proxy_env "$domain" "$BACKEND_PORT" "https" "$HTTPS_PUBLIC_PORT" "$HTTP_ACME_PORT"
  fi
  if [[ "$HTTPS_PUBLIC_PORT" == "443" ]]; then
    nginx_log "Nginx + пользовательские сертификаты: https://${domain}/"
  else
    nginx_log "Nginx + пользовательские сертификаты: https://${domain}:${HTTPS_PUBLIC_PORT}/"
  fi
  nginx_finalize_nginx_mode "nginx_custom" "$domain"
  nginx_restart_panel_if_needed
}

setup_uvicorn_letsencrypt() {
  resolve_domain true
  local domain="$DOMAIN"
  local email="${EMAIL:-}"
  if [[ -z "${email:-}" ]] && ! nginx_is_non_interactive; then
    read -r -p "Email для Let's Encrypt (ENTER — пропустить): " email
  fi
  resolve_backend_port

  # Порт 80 нужен уже для выпуска; остальные правила — после публикации.
  if [[ "${NGINX_SKIP_FIREWALL:-false}" != true ]]; then
    # shellcheck source=scripts/firewall-setup.sh
    source "$ROOT_DIR/scripts/firewall-setup.sh"
    firewall_apply_direct_port 80 || {
      [[ -z "${APAZ_PUBLISH_JOURNAL:-}" ]] || nginx_die "Не удалось открыть порт 80"
      nginx_warn "Не удалось открыть порт 80 — откройте вручную"
    }
  fi
  # NGINX_FAIL_SOFT=true (установщик): сертификат не выдан — код 3, установка продолжается без HTTPS.
  if ! nginx_obtain_letsencrypt_cert "$domain" "$email"; then
    exit 3
  fi
  local cert key
  cert="$(nginx_letsencrypt_dir)/live/${domain}/fullchain.pem"
  key="$(nginx_letsencrypt_dir)/live/${domain}/privkey.pem"
  nginx_retire_site "$NGINX_PREVIOUS_DOMAIN" || true
  nginx_apply_direct_https_env "$domain" "$BACKEND_PORT" "$cert" "$key" "${ENFORCE_HTTPS:-true}"
  systemctl enable --now snap.certbot.renew.timer 2>/dev/null || \
    systemctl enable --now certbot.timer 2>/dev/null || true
  if [[ "$BACKEND_PORT" == "443" ]]; then
    nginx_log "HTTPS на uvicorn + Let's Encrypt: https://${domain}/"
  else
    nginx_log "HTTPS на uvicorn + Let's Encrypt: https://${domain}:${BACKEND_PORT}/"
  fi
  nginx_finalize_uvicorn_mode "uvicorn_le" "$domain" "$BACKEND_PORT"
  if systemctl is-active --quiet nginx 2>/dev/null; then
    nginx_warn "Порт 80 занят nginx других сайтов: certbot не сможет сам продлить сертификат ${domain}. Публикуйте панель через nginx или продлевайте вручную"
  else
    nginx_le_align_renewal "$domain" standalone
  fi
  nginx_restart_panel_if_needed
}

setup_uvicorn_selfsigned() {
  local domain
  domain="$(nginx_resolve_selfsigned_cn)"
  [[ -n "$domain" ]] || nginx_die "Не удалось определить CN для самоподписанного сертификата"
  require_safe_domain "$domain"
  resolve_backend_port

  mkdir -p "$(dirname "$NGINX_SELF_SIGNED_KEY")"
  local need_cert=true
  if [[ -f "$NGINX_SELF_SIGNED_CERT" ]]; then
    if openssl x509 -in "$NGINX_SELF_SIGNED_CERT" -noout -subject 2>/dev/null | grep -q "CN=${domain}"; then
      need_cert=false
    else
      nginx_log "Перевыпуск самоподписанного сертификата для CN=${domain}"
    fi
  fi
  if [[ "$need_cert" == "true" ]]; then
    nginx_publish_record contents "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY"
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
      -keyout "$NGINX_SELF_SIGNED_KEY" \
      -out "$NGINX_SELF_SIGNED_CERT" \
      -subj "/CN=${domain}" >/dev/null 2>&1
  fi
  nginx_retire_site "$NGINX_PREVIOUS_DOMAIN" || true
  nginx_apply_direct_https_env "$domain" "$BACKEND_PORT" "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY" \
    "${ENFORCE_HTTPS:-true}"
  if [[ "$BACKEND_PORT" == "443" ]]; then
    nginx_log "HTTPS на uvicorn + самоподписанный SSL: https://${domain}/"
  else
    nginx_log "HTTPS на uvicorn + самоподписанный SSL: https://${domain}:${BACKEND_PORT}/"
  fi
  nginx_finalize_uvicorn_mode "uvicorn_selfsigned" "$domain" "$BACKEND_PORT"
  nginx_restart_panel_if_needed
}

setup_uvicorn_custom_certs() {
  local domain="${DOMAIN:-}"
  local cert_path="${SSL_CERT:-}"
  local key_path="${SSL_KEY:-}"

  if [[ -z "$domain" ]]; then
    resolve_domain true
    domain="$DOMAIN"
  fi
  require_safe_domain "$domain"
  if [[ -z "$cert_path" ]]; then
    if nginx_resolve_existing_ssl_paths "$domain"; then
      cert_path="$SSL_CERT"
      key_path="$SSL_KEY"
      nginx_log "Используются найденные сертификаты: $cert_path"
    elif nginx_is_non_interactive; then
      nginx_die "SSL_CERT обязателен в неинтерактивном режиме (укажите пути или DOMAIN с Let's Encrypt)"
    else
      read -r -p "Путь к сертификату (.crt/.pem): " cert_path
    fi
  fi
  if [[ -z "$key_path" ]]; then
    if [[ -n "${SSL_KEY:-}" ]]; then
      key_path="$SSL_KEY"
    elif nginx_is_non_interactive; then
      nginx_die "SSL_KEY обязателен в неинтерактивном режиме"
    else
      read -r -p "Путь к приватному ключу (.key): " key_path
    fi
  fi
  require_safe_ssl_paths "$cert_path" "$key_path"
  [[ -f "$cert_path" && -f "$key_path" ]] || nginx_die "Файлы сертификата не найдены"
  resolve_backend_port
  nginx_retire_site "$NGINX_PREVIOUS_DOMAIN" || true
  nginx_apply_direct_https_env "$domain" "$BACKEND_PORT" "$cert_path" "$key_path" "${ENFORCE_HTTPS:-true}"
  if [[ "$BACKEND_PORT" == "443" ]]; then
    nginx_log "HTTPS на uvicorn + пользовательские сертификаты: https://${domain}/"
  else
    nginx_log "HTTPS на uvicorn + пользовательские сертификаты: https://${domain}:${BACKEND_PORT}/"
  fi
  nginx_finalize_uvicorn_mode "uvicorn_custom" "$domain" "$BACKEND_PORT"
  nginx_restart_panel_if_needed
}

choose_https_type() {
  echo
  echo "Выберите тип HTTPS:"
  echo "  1) Nginx reverse proxy + Let's Encrypt (рекомендуется)"
  echo "  2) Nginx + самоподписанный сертификат"
  echo "  3) Nginx + собственные сертификаты"
  echo "  4) HTTPS на uvicorn + Let's Encrypt (без nginx)"
  echo "  5) HTTPS на uvicorn + собственные сертификаты (без nginx)"
  echo "  6) HTTPS на uvicorn + самоподписанный (без nginx)"
  read -r -p "Ваш выбор [1-6]: " choice
  case "$choice" in
    1) setup_nginx_letsencrypt ;;
    2) setup_nginx_selfsigned ;;
    3) setup_nginx_custom_certs ;;
    4) setup_uvicorn_letsencrypt ;;
    5) setup_uvicorn_custom_certs ;;
    6) setup_uvicorn_selfsigned ;;
    *) nginx_die "Неверный выбор" ;;
  esac
}

choose_installation_type() {
  echo
  echo "Выберите способ публикации AdminPanelAZ:"
  echo "  1) HTTPS (Nginx или uvicorn — см. следующий шаг)"
  echo "  2) HTTP — uvicorn напрямую без TLS (только LAN / тесты, не для интернета)"
  read -r -p "Ваш выбор [1-2]: " choice
  case "$choice" in
    1) choose_https_type ;;
    2) setup_http_direct ;;
    *) nginx_die "Неверный выбор" ;;
  esac
}

main() {
  nginx_require_root
  mkdir -p "$(dirname "$ENV_FILE")"
  touch "$ENV_FILE"

  local cmd="${1:-}"
  if [[ "$cmd" == "--non-interactive" ]]; then
    NON_INTERACTIVE=true
    shift
    cmd="${1:-}"
  fi

  case "$cmd" in
    --http)
      BACKEND_PORT="${BACKEND_PORT:-$(nginx_env_get BACKEND_PORT)}"
      BACKEND_PORT="${BACKEND_PORT:-$DEFAULT_PORT}"
      setup_http_direct
      ;;
    --nginx-le)
      setup_nginx_letsencrypt
      ;;
    --nginx-selfsigned)
      setup_nginx_selfsigned
      ;;
    --nginx-custom)
      setup_nginx_custom_certs
      ;;
    --uvicorn-le)
      setup_uvicorn_letsencrypt
      ;;
    --uvicorn-selfsigned)
      setup_uvicorn_selfsigned
      ;;
    --uvicorn-custom)
      setup_uvicorn_custom_certs
      ;;
    --change|"")
      nginx_is_non_interactive && nginx_die "Интерактивный режим недоступен без TTY; укажите --http, --nginx-le, --uvicorn-custom и т.д."
      choose_installation_type
      ;;
    --help|-h)
      usage
      ;;
    *)
      usage
      nginx_die "Неизвестный аргумент: ${cmd:-}"
      ;;
  esac

  cat <<EOF

Готово. Проверка:
  nginx -t
  systemctl status nginx
  systemctl status ${SERVICE_NAME}
  curl -kI https://\${DOMAIN:-127.0.0.1}/api/health

Конфигурация backend: ${ENV_FILE}
EOF
}

main "$@"
