#!/usr/bin/env bash
# Общие функции для настройки Nginx (AdminPanelAZ, по образцу AdminAntizapret ssl_setup.sh)

# shellcheck source=scripts/system-packages.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/system-packages.sh"

nginx_common_init() {
  : "${ROOT_DIR:?ROOT_DIR не задан}"
  : "${ENV_FILE:?ENV_FILE не задан}"
  # shellcheck source=scripts/env-file.sh
  source "${ROOT_DIR}/scripts/env-file.sh"
  NGINX_TEMPLATE_DIR="${ROOT_DIR}/deploy/nginx"
  NGINX_SELF_SIGNED_CERT="${NGINX_SELF_SIGNED_CERT:-/etc/ssl/certs/adminpanelaz.crt}"
  NGINX_SELF_SIGNED_KEY="${NGINX_SELF_SIGNED_KEY:-/etc/ssl/private/adminpanelaz.key}"
  if [[ -n "${APAZ_PUBLISH_JOURNAL:-}" ]]; then
    nginx_publish_record check
    # sed -i в env-file.sh иначе подменит саму ссылку.
    ENV_FILE="$(readlink -e -- "$ENV_FILE")" || nginx_die "Не найден .env"
  fi
}

# Вызовы бывают под `if` и `|| true`: одного set -e для защиты от записи без снимка мало.
nginx_publish_record() {
  [[ -n "${APAZ_PUBLISH_JOURNAL:-}" ]] || return 0
  ENV_FILE="$ENV_FILE" bash "$ROOT_DIR/scripts/publication-journal.sh" "$@" \
    || nginx_die "Не удалось записать журнал публикации"
}

nginx_publish_record_site() {
  nginx_publish_record file "$1" "$2"
  nginx_publish_record contents "$1"
}

nginx_log() {
  # stderr: callers often capture stdout (e.g. conf="$(nginx_render_template …)")
  echo "[nginx-setup] $*" >&2
}

nginx_warn() {
  echo "[nginx-setup] ВНИМАНИЕ: $*" >&2
}

nginx_die() {
  echo "[nginx-setup] ОШИБКА: $*" >&2
  exit 1
}

nginx_require_root() {
  [[ "$(id -u)" -eq 0 ]] || nginx_die "Запустите от root: sudo $0"
}

nginx_is_non_interactive() {
  [[ "$NON_INTERACTIVE" == "true" || "$NON_INTERACTIVE" == "1" ]] || [[ ! -t 0 ]]
}

# Перезапуск панели после правки .env или vhost. SKIP_PANEL_RESTART=true|1 — отложить: перезапуск
# сделает фоновая задача панели после завершения публикации.
nginx_restart_panel_if_needed() {
  local service="${SERVICE_NAME:-adminpanelaz}"
  if [[ "${SKIP_PANEL_RESTART:-false}" == "true" || "${SKIP_PANEL_RESTART:-false}" == "1" ]]; then
    nginx_log "Перезапуск панели отложен (SKIP_PANEL_RESTART)"
    return 0
  fi
  if systemctl is-enabled "$service" >/dev/null 2>&1 \
    || systemctl cat "$service" >/dev/null 2>&1; then
    systemctl restart "$service" 2>/dev/null || nginx_warn "Не удалось перезапустить $service"
  else
    nginx_warn "Перезапустите панель вручную: systemctl restart $service"
  fi
}

nginx_validate_port() {
  local value="$1"
  local label="$2"
  [[ "$value" =~ ^[0-9]+$ ]] && ((value >= 1 && value <= 65535)) || nginx_die "${label}: некорректный порт (1-65535)"
}

# Путь к setup AntiZapret (OPENVPN_HOST / WIREGUARD_HOST).
nginx_az_setup_path() {
  echo "${ANTIZAPRET_PATH:-/root/antizapret}/setup"
}

# Прочитать значение KEY= из setup AZ (пусто, если файла/ключа нет).
nginx_read_az_setup_value() {
  local key="$1"
  local setup
  setup="$(nginx_az_setup_path)"
  [[ -f "$setup" ]] || return 0
  grep -E "^${key}=" "$setup" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '\r' || true
}

# Нормализация host для сравнения с доменом панели.
nginx_normalize_host() {
  local host="${1:-}"
  host="${host%%:*}"
  host="${host%%/*}"
  host="${host,,}"
  host="${host%.}"
  echo "$host"
}

# Сообщение о конфликте DOMAIN с AZ hosts; 0 = ок, 1 = конфликт (текст в stdout).
nginx_az_vpn_host_conflict_message() {
  local domain
  domain="$(nginx_normalize_host "${1:-}")"
  [[ -n "$domain" ]] || return 0

  local ovpn wg
  ovpn="$(nginx_normalize_host "$(nginx_read_az_setup_value OPENVPN_HOST)")"
  wg="$(nginx_normalize_host "$(nginx_read_az_setup_value WIREGUARD_HOST)")"

  local matched=""
  if [[ -n "$ovpn" && "$domain" == "$ovpn" ]]; then
    matched="OPENVPN_HOST=${ovpn}"
  fi
  if [[ -n "$wg" && "$domain" == "$wg" ]]; then
    if [[ -n "$matched" ]]; then
      matched="${matched}, WIREGUARD_HOST=${wg}"
    else
      matched="WIREGUARD_HOST=${wg}"
    fi
  fi
  [[ -z "$matched" ]] && return 0

  echo "Домен панели «${domain}» совпадает с ${matched} в $(nginx_az_setup_path). Через конфиг AntiZapret этот адрес уходит в туннель — локальная панель станет недоступна. Укажите отдельный домен для панели (например panel.example.com)."
  return 1
}

# Запрет: DOMAIN панели = OPENVPN_HOST или WIREGUARD_HOST (иначе панель недоступна через AZ).
nginx_assert_domain_not_az_vpn_host() {
  local msg=""
  if ! msg="$(nginx_az_vpn_host_conflict_message "${1:-}")"; then
    nginx_die "$msg"
  fi
}

nginx_env_get() {
  env_file_get "$ENV_FILE" "$1"
}

# Первый IPv4 сервера (для CN самоподписанного cert, если домен не задан).
nginx_server_primary_ip() {
  local ip=""
  ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  if [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "$ip"
    return 0
  fi
  if command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}')"
    if [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
      echo "$ip"
      return 0
    fi
  fi
  return 1
}

# CN для самоподписанного сертификата: домен из аргумента/DOMAIN или IP сервера.
nginx_resolve_selfsigned_cn() {
  local domain="${1:-${DOMAIN:-}}"
  domain="${domain%%:*}"
  domain="${domain// /}"
  if [[ -n "$domain" ]]; then
    echo "$domain"
    return 0
  fi
  if nginx_server_primary_ip; then
    return 0
  fi
  hostname -f 2>/dev/null || hostname
}

# Подставить SSL_CERT/SSL_KEY из .env, Let's Encrypt или самоподписанного cert (без повторного ввода).
nginx_resolve_existing_ssl_paths() {
  local domain="${1:-${DOMAIN:-}}"
  domain="${domain%%:*}"

  if [[ -n "${SSL_CERT:-}" && -n "${SSL_KEY:-}" ]]; then
    return 0
  fi

  local cert key
  cert="$(nginx_env_get SSL_CERT)"
  key="$(nginx_env_get SSL_KEY)"
  if [[ -f "$cert" && -f "$key" ]]; then
    SSL_CERT="$cert"
    SSL_KEY="$key"
    return 0
  fi

  if [[ -n "$domain" ]]; then
    cert="$(nginx_letsencrypt_dir)/live/${domain}/fullchain.pem"
    key="$(nginx_letsencrypt_dir)/live/${domain}/privkey.pem"
    if [[ -f "$cert" && -f "$key" ]]; then
      SSL_CERT="$cert"
      SSL_KEY="$key"
      return 0
    fi
  fi

  if [[ -f "$NGINX_SELF_SIGNED_CERT" && -f "$NGINX_SELF_SIGNED_KEY" ]]; then
    SSL_CERT="$NGINX_SELF_SIGNED_CERT"
    SSL_KEY="$NGINX_SELF_SIGNED_KEY"
    return 0
  fi

  return 1
}

# Формат домена (FQDN) для публикации панели: буква/цифра, затем буквы, цифры, точки и дефисы, TLD ≥2 букв.
nginx_is_valid_domain() {
  [[ "${1:-}" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$ ]]
}

nginx_validate_domain() {
  nginx_is_valid_domain "${1:-}" || nginx_die "Неверный формат домена: ${1:-}"
}

# Домен или IPv4 для server_name, CN сертификата и .env: только буквы, цифры, точки и дефисы.
nginx_is_safe_host() {
  [[ "$1" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$ ]]
}

# Путь к сертификату или ключу, который подставляется в vhost и .env.
nginx_is_safe_file_path() {
  [[ "$1" =~ ^/[A-Za-z0-9._/@+-]+$ ]]
}

nginx_env_set() {
  [[ "$2" != *$'\n'* && "$2" != *$'\r'* ]] || nginx_die "$1: перевод строки в значении недопустим"
  env_file_set "$ENV_FILE" "$1" "$2"
}

nginx_env_unset() {
  env_file_unset "$ENV_FILE" "$1"
}

nginx_conf_basename() {
  local domain="$1"
  printf '%s\n' "${domain//./_}"
}

nginx_sites_available_dir() {
  printf '%s' "${NGINX_SITES_AVAILABLE_DIR:-/etc/nginx/sites-available}"
}

nginx_sites_enabled_dir() {
  printf '%s' "${NGINX_SITES_ENABLED_DIR:-/etc/nginx/sites-enabled}"
}

nginx_acme_webroot() {
  printf '%s' "${NGINX_ACME_WEBROOT:-/var/www/html}"
}

nginx_letsencrypt_dir() {
  printf '%s' "${LETSENCRYPT_DIR:-/etc/letsencrypt}"
}

nginx_conf_d_dir() {
  printf '%s' "${NGINX_CONF_D_DIR:-/etc/nginx/conf.d}"
}

nginx_backups_dir() {
  printf '%s' "${NGINX_BACKUPS_DIR:-/etc/nginx/backups}"
}

# Откат установки сайта при неудачном nginx -t. Первое изменение файла за запуск запоминает его
# исходный вид (копия cp -a или отметка «файла не было»); откат возвращает все запомненные файлы,
# фиксация удаляет копии. Состояние — в файлах, а не в переменных: часть файлов пишется из
# подоболочек conf="$(nginx_render_template …)". Каталог — в backups: копия чужого vhost в
# sites-enabled попала бы под include sites-enabled/*. Идентификатор не только PID: каталог,
# оставшийся после аварийного выхода, не должен подхватиться запуском с тем же PID.
: "${NGINX_INSTALL_TXN_ID:=$$.$(date +%s%N)}"

nginx_install_txn_dir() {
  printf '%s/.apaz-install.%s' "$(nginx_backups_dir)" "$NGINX_INSTALL_TXN_ID"
}

# Путь запоминается как есть: симлинк — как симлинк (для rm/mv по этому пути).
nginx_install_txn_remember() {
  local path="$1" dir n
  nginx_publish_record file "$path"
  dir="$(nginx_install_txn_dir)"
  mkdir -p "$dir"
  touch "$dir/manifest"
  grep -Fxq -- "$path" "$dir/manifest" && return 0
  n="$(wc -l <"$dir/manifest")"
  if [[ -e "$path" || -L "$path" ]]; then
    cp -a -- "$path" "$dir/${n}.orig"
  fi
  printf '%s\n' "$path" >>"$dir/manifest"
}

# Для записи содержимого через симлинк (cp, >, sed --follow-symlinks): запоминается цель.
nginx_install_txn_remember_contents() {
  local path="$1" real
  real="$(readlink -f -- "$path" 2>/dev/null || true)"
  nginx_install_txn_remember "${real:-$path}"
}

nginx_install_txn_rollback() {
  local dir path n=0
  dir="$(nginx_install_txn_dir)"
  [[ -d "$dir" ]] || return 0
  if [[ -f "$dir/manifest" ]]; then
    while IFS= read -r path; do
      if [[ -e "$dir/${n}.orig" || -L "$dir/${n}.orig" ]]; then
        mv -f -- "$dir/${n}.orig" "$path"
      else
        rm -f -- "$path"
      fi
      n=$((n + 1))
    done <"$dir/manifest"
  fi
  rm -rf -- "$dir"
}

nginx_install_txn_commit() {
  local dir
  dir="$(nginx_install_txn_dir)"
  [[ -d "$dir" ]] || return 0
  rm -rf -- "$dir"
}

nginx_install_txn_abort() {
  nginx_install_txn_rollback
  nginx_die "$1 — изменения файлов nginx откатаны, nginx не перезагружался"
}

nginx_conf_paths() {
  local domain="$1"
  local base
  base="$(nginx_conf_basename "$domain")"
  NGINX_CONF_FILE="$(nginx_sites_available_dir)/${base}"
  NGINX_ENABLED_LINK="$(nginx_sites_enabled_dir)/${base}"
}

# Long FQDNs (e.g. portal.panel.example.com) need a larger hash bucket than nginx defaults (32/64).
# Sets NGINX_HASH_SNIPPET_* for transactional rollback from nginx_install_site.
nginx_server_names_hash_dest() {
  printf '%s/adminpanelaz-server-names-hash.conf' "$(nginx_conf_d_dir)"
}

nginx_hash_bucket_size_from_file() {
  local f="$1" size=""
  [[ -f "$f" ]] || {
    printf '0'
    return 0
  }
  size="$(grep -E '^\s*server_names_hash_bucket_size\s+[0-9]+' "$f" 2>/dev/null | head -1 | awk '{print $2}' | tr -d ';' || true)"
  if [[ "$size" =~ ^[0-9]+$ ]]; then
    printf '%s' "$size"
  else
    printf '0'
  fi
}

nginx_ensure_server_names_hash() {
  local src dest dir existing_size
  local required=128
  src="${NGINX_TEMPLATE_DIR}/adminpanelaz-server-names-hash.conf"
  dir="$(nginx_conf_d_dir)"
  dest="$(nginx_server_names_hash_dest)"
  nginx_publish_record contents "$dest"
  [[ -f "$src" ]] || nginx_die "Нет шаблона server_names_hash: ${src}"
  mkdir -p "$dir"

  NGINX_HASH_SNIPPET_DEST="$dest"
  NGINX_HASH_SNIPPET_BAK=""
  NGINX_HASH_SNIPPET_CREATED=false
  NGINX_HASH_SNIPPET_CHANGED=false

  if [[ -f "$dest" ]]; then
    if cmp -s "$src" "$dest"; then
      return 0
    fi
    existing_size="$(nginx_hash_bucket_size_from_file "$dest")"
    if (( existing_size >= required )); then
      nginx_log "Snippet server_names_hash уже достаточный (bucket_size=${existing_size}): ${dest}"
      return 0
    fi
    NGINX_HASH_SNIPPET_BAK="${dest}.apaz-hash.bak.$$"
    cp -a "$dest" "$NGINX_HASH_SNIPPET_BAK"
    cp "$src" "$dest"
    NGINX_HASH_SNIPPET_CHANGED=true
  else
    cp "$src" "$dest"
    NGINX_HASH_SNIPPET_CREATED=true
    NGINX_HASH_SNIPPET_CHANGED=true
  fi
  nginx_log "Snippet server_names_hash: ${dest}"
}

nginx_privacy_log_dest() {
  printf '%s/adminpanelaz-privacy-log.conf' "$(nginx_conf_d_dir)"
}

nginx_ensure_privacy_log() {
  local src dest dir
  src="${NGINX_TEMPLATE_DIR}/adminpanelaz-privacy-log.conf"
  dir="$(nginx_conf_d_dir)"
  dest="$(nginx_privacy_log_dest)"
  nginx_publish_record contents "$dest"
  [[ -f "$src" ]] || nginx_die "Нет шаблона privacy-log: ${src}"
  mkdir -p "$dir"
  NGINX_PRIVACY_LOG_DEST="$dest"
  NGINX_PRIVACY_LOG_BAK=""
  NGINX_PRIVACY_LOG_CHANGED=false
  if [[ -f "$dest" ]]; then
    if cmp -s "$src" "$dest"; then
      return 0
    fi
    NGINX_PRIVACY_LOG_BAK="${dest}.apaz-privacy.bak.$$"
    cp -a "$dest" "$NGINX_PRIVACY_LOG_BAK"
    cp "$src" "$dest"
    NGINX_PRIVACY_LOG_CHANGED=true
  else
    cp "$src" "$dest"
    NGINX_PRIVACY_LOG_CHANGED=true
  fi
  nginx_log "Snippet privacy access log: ${dest}"
}

nginx_rollback_privacy_log() {
  local dest="${NGINX_PRIVACY_LOG_DEST:-}"
  [[ -n "$dest" ]] || return 0
  [[ "${NGINX_PRIVACY_LOG_CHANGED:-false}" == "true" ]] || return 0
  if [[ -n "${NGINX_PRIVACY_LOG_BAK:-}" && -f "$NGINX_PRIVACY_LOG_BAK" ]]; then
    mv -f "$NGINX_PRIVACY_LOG_BAK" "$dest"
  else
    rm -f "$dest"
  fi
  NGINX_PRIVACY_LOG_CHANGED=false
  NGINX_PRIVACY_LOG_BAK=""
}

nginx_cleanup_privacy_log_bak() {
  if [[ -n "${NGINX_PRIVACY_LOG_BAK:-}" && -f "$NGINX_PRIVACY_LOG_BAK" ]]; then
    rm -f "$NGINX_PRIVACY_LOG_BAK"
  fi
  NGINX_PRIVACY_LOG_BAK=""
}

nginx_rollback_server_names_hash() {
  local dest="${NGINX_HASH_SNIPPET_DEST:-}"
  [[ -n "$dest" ]] || return 0
  [[ "${NGINX_HASH_SNIPPET_CHANGED:-false}" == "true" ]] || return 0
  if [[ -n "${NGINX_HASH_SNIPPET_BAK:-}" && -f "$NGINX_HASH_SNIPPET_BAK" ]]; then
    mv -f "$NGINX_HASH_SNIPPET_BAK" "$dest"
  elif [[ "${NGINX_HASH_SNIPPET_CREATED:-false}" == "true" ]]; then
    rm -f "$dest"
  fi
  NGINX_HASH_SNIPPET_CHANGED=false
  NGINX_HASH_SNIPPET_BAK=""
  NGINX_HASH_SNIPPET_CREATED=false
}

nginx_cleanup_server_names_hash_bak() {
  if [[ -n "${NGINX_HASH_SNIPPET_BAK:-}" && -f "$NGINX_HASH_SNIPPET_BAK" ]]; then
    rm -f "$NGINX_HASH_SNIPPET_BAK"
  fi
  NGINX_HASH_SNIPPET_BAK=""
}

# Refuse to stop a live nginx when disk config already fails nginx -t.
nginx_assert_config_ok_before_stop() {
  if ! command -v nginx >/dev/null 2>&1; then
    return 0
  fi
  if ! nginx -t >/dev/null 2>&1; then
    nginx_die "nginx -t сейчас не проходит — standalone не будет останавливать nginx. Удалите битый site из sites-enabled/conf.d или исправьте конфиг, затем повторите."
  fi
}

nginx_tcp_port_is_listening() {
  local port="$1" line addr
  [[ "$port" =~ ^[0-9]+$ ]] || return 1
  command -v ss >/dev/null 2>&1 || return 1
  while IFS= read -r line; do
    addr="$(printf '%s\n' "$line" | awk '{print $4}')"
    case "$addr" in
      *":${port}" | *":${port}]") return 0 ;;
    esac
  done < <(ss -tlnH 2>/dev/null || ss -tln 2>/dev/null | tail -n +2 || true)
  return 1
}

nginx_describe_tcp_port_listeners() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -tlnp "sport = :${port}" 2>/dev/null || ss -tlnp 2>/dev/null | grep -E ":${port}\\b" || true
  else
    printf '(ss недоступен — не удалось перечислить слушателей порта %s)\n' "$port"
  fi
}

nginx_assert_ss_for_tcp_port_check() {
  if ! command -v ss >/dev/null 2>&1; then
    nginx_die "Для проверки, что TCP-порт свободен перед certbot standalone, нужна утилита ss (пакет iproute2). Установите ss и повторите настройку портала."
  fi
}

nginx_wait_tcp_port_free() {
  local port="${1:-80}"
  local attempts="${2:-20}"
  local i
  nginx_assert_ss_for_tcp_port_check
  for ((i = 1; i <= attempts; i++)); do
    if ! nginx_tcp_port_is_listening "$port"; then
      return 0
    fi
    sleep 0.25
  done
  nginx_die "Порт ${port} всё ещё занят после остановки nginx (Let's Encrypt standalone нужен свободный IPv4 :${port}). Слушатели:
$(nginx_describe_tcp_port_listeners "$port")
Остановите процесс на :${port} и повторите настройку портала."
}

nginx_stop_for_standalone_acme() {
  local http_port="${1:-80}"
  nginx_assert_config_ok_before_stop
  nginx_assert_ss_for_tcp_port_check
  if systemctl is-active --quiet nginx 2>/dev/null || nginx_tcp_port_is_listening "$http_port"; then
    nginx_log "Останавливаем nginx, чтобы освободить порт ${http_port} для certbot standalone…"
    NGINX_STOPPED_FOR_ACME=true
    if ! systemctl stop nginx; then
      nginx_die "Не удалось остановить nginx перед certbot standalone (порт ${http_port}). Исправьте unit/nginx и повторите."
    fi
  fi
  if nginx_tcp_port_is_listening "$http_port"; then
    nginx_log "Порт ${http_port} ещё занят — ждём освобождения…"
  fi
  nginx_wait_tcp_port_free "$http_port" 40
}

nginx_acme_temp_site_basename() {
  local domain="$1"
  printf 'adminpanelaz-acme-%s' "$(nginx_conf_basename "$domain")"
}

nginx_acme_default_stash_paths() {
  local base="$1"
  local enabled_dir
  enabled_dir="$(nginx_sites_enabled_dir)"
  NGINX_ACME_DEFAULT_STASH="${enabled_dir}/.adminpanelaz-acme-default-stash-${base}"
  NGINX_ACME_DEFAULT_STASH_COPY="${NGINX_ACME_DEFAULT_STASH}.copy"
}

# Стоковый sites-enabled/default пакета nginx: симлинк на sites-available/default (Debian ставит абсолютный путь).
# Изменённый default — чужой сайт, его не убираем.
nginx_enabled_default_is_stock() {
  local link target
  link="$(nginx_sites_enabled_dir)/default"
  [[ -L "$link" ]] || return 1
  target="$(readlink -- "$link")"
  [[ "$target" == "../sites-available/default" || "$target" == "$(nginx_sites_available_dir)/default" ]]
}

# Remember sites-enabled/default before temp ACME removes it (restore on failure or remove helper).
nginx_acme_stash_enabled_default() {
  local base="$1"
  local enabled_dir default_path stash copy_path target
  enabled_dir="$(nginx_sites_enabled_dir)"
  default_path="${enabled_dir}/default"
  nginx_acme_default_stash_paths "$base"
  stash="$NGINX_ACME_DEFAULT_STASH"
  copy_path="$NGINX_ACME_DEFAULT_STASH_COPY"
  [[ -e "$stash" ]] && return 0
  [[ -e "$default_path" || -L "$default_path" ]] || return 0
  if [[ -L "$default_path" ]]; then
    target="$(readlink "$default_path" 2>/dev/null || true)"
    [[ -n "$target" ]] || return 0
    printf 'symlink\n%s\n' "$target" >"$stash"
  elif [[ -f "$default_path" ]]; then
    cp -a "$default_path" "$copy_path"
    printf 'file\n%s\n' "$copy_path" >"$stash"
  fi
}

nginx_acme_restore_enabled_default() {
  local base="$1"
  local enabled_dir default_path stash copy_path kind target
  enabled_dir="$(nginx_sites_enabled_dir)"
  default_path="${enabled_dir}/default"
  nginx_acme_default_stash_paths "$base"
  stash="$NGINX_ACME_DEFAULT_STASH"
  copy_path="$NGINX_ACME_DEFAULT_STASH_COPY"
  [[ -f "$stash" ]] || return 0
  kind="$(sed -n '1p' "$stash")"
  target="$(sed -n '2p' "$stash")"
  rm -f "$stash" "$copy_path"
  case "$kind" in
    symlink)
      [[ -n "$target" ]] || return 0
      ln -sf "$target" "$default_path"
      ;;
    file)
      [[ -n "$target" && -f "$target" ]] || return 0
      cp -a "$target" "$default_path"
      rm -f "$target"
      ;;
  esac
}

# Temporary HTTP-only vhost so certbot --webroot works before the real portal HTTPS site exists.
nginx_install_temp_acme_http_vhost() {
  local domain="$1"
  local http_port="${2:-80}"
  local base available_dir enabled_dir conf_file enabled_link conf
  domain="$(nginx_normalize_host "$domain")"
  [[ -n "$domain" ]] || return 0
  http_port="${http_port:-80}"

  nginx_ensure_server_names_hash
  nginx_ensure_privacy_log
  mkdir -p "$(nginx_acme_webroot)/.well-known/acme-challenge"
  base="$(nginx_acme_temp_site_basename "$domain")"
  available_dir="$(nginx_sites_available_dir)"
  enabled_dir="$(nginx_sites_enabled_dir)"
  mkdir -p "$available_dir" "$enabled_dir"
  conf_file="${available_dir}/${base}"
  enabled_link="${enabled_dir}/${base}"

  nginx_publish_record_site "$conf_file" "$enabled_link"
  nginx_acme_default_stash_paths "$base"
  nginx_publish_record file "$enabled_dir/default" "$NGINX_ACME_DEFAULT_STASH" "$NGINX_ACME_DEFAULT_STASH_COPY"
  conf="$(cat <<EOF
# Temporary ACME webroot (AdminPanelAZ) — removed after cert issue / portal vhost install
server {
    listen ${http_port};
    listen [::]:${http_port};
    server_name ${domain};

    location /.well-known/acme-challenge/ {
        root $(nginx_acme_webroot);
    }

    location / {
        default_type text/plain;
        return 404;
    }
}
EOF
)"
  printf '%s\n' "$conf" >"$conf_file"
  ln -sf "$conf_file" "$enabled_link"
  if nginx_enabled_default_is_stock; then
    nginx_acme_stash_enabled_default "$base"
    rm -f "${enabled_dir}/default"
  fi

  if ! nginx -t >/dev/null 2>&1; then
    rm -f "$enabled_link" "$conf_file"
    nginx_acme_restore_enabled_default "$base"
    nginx_rollback_server_names_hash
    nginx_rollback_privacy_log
    nginx_warn "Временный ACME vhost для ${domain} не прошёл nginx -t — пробуем без webroot"
    return 1
  fi
  nginx_cleanup_server_names_hash_bak
  nginx_cleanup_privacy_log_bak
  if systemctl is-active --quiet nginx 2>/dev/null; then
    systemctl reload nginx >/dev/null 2>&1 || systemctl restart nginx >/dev/null 2>&1 || true
  else
    systemctl start nginx >/dev/null 2>&1 || true
  fi
  nginx_log "Временный ACME HTTP vhost: ${domain} (порт ${http_port})"
  return 0
}

nginx_remove_temp_acme_http_vhost() {
  local domain="$1"
  local base available_dir enabled_dir
  domain="$(nginx_normalize_host "$domain")"
  [[ -n "$domain" ]] || return 0
  base="$(nginx_acme_temp_site_basename "$domain")"
  available_dir="$(nginx_sites_available_dir)"
  enabled_dir="$(nginx_sites_enabled_dir)"
  rm -f "${enabled_dir}/${base}" "${available_dir}/${base}"
  nginx_acme_restore_enabled_default "$base"
  if systemctl is-active --quiet nginx 2>/dev/null; then
    nginx -t >/dev/null 2>&1 && systemctl reload nginx >/dev/null 2>&1 || true
  fi
}

nginx_ensure_certbot() {
  if command -v certbot >/dev/null 2>&1; then
    return 0
  fi
  if command -v snap >/dev/null 2>&1; then
    snap install core >/dev/null 2>&1 || snap refresh core >/dev/null 2>&1 || true
    snap install --classic certbot >/dev/null 2>&1 || snap refresh certbot >/dev/null 2>&1 || true
    ln -sf /snap/bin/certbot /usr/bin/certbot >/dev/null 2>&1 || true
  fi
  if ! command -v certbot >/dev/null 2>&1; then
    ap_apt_get install -y -qq certbot --no-install-recommends >/dev/null 2>&1 || return 1
  fi
  command -v certbot >/dev/null 2>&1
}

nginx_ensure_nginx() {
  if command -v nginx >/dev/null 2>&1; then
    return 0
  fi
  ap_apt_get update -qq
  ap_apt_get install -y -qq nginx >/dev/null 2>&1
}

nginx_https_redirect_suffix() {
  local https_port="${1:-443}"
  if [[ "$https_port" == "443" ]]; then
    printf ''
  else
    printf ':%s' "$https_port"
  fi
}

nginx_public_origin_host() {
  local domain="$1"
  local https_port="${2:-443}"
  printf '%s%s' "$domain" "$(nginx_https_redirect_suffix "$https_port")"
}

nginx_normalize_access_path() {
  local raw="${1:-}"
  raw="${raw// /}"
  raw="${raw#/}"
  raw="${raw%/}"
  if [[ -z "$raw" ]]; then
    printf ''
    return 0
  fi
  if [[ "$raw" == *".."* ]]; then
    nginx_die "ACCESS_PATH не должен содержать '..'"
  fi
  if [[ ! "$raw" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*(/[a-zA-Z0-9][a-zA-Z0-9_-]*)*$ ]]; then
    nginx_die "Некорректный ACCESS_PATH: ${raw}"
  fi
  # Те же занятые адреса, что в backend/app/services/panel_paths.py: с ними панель не запустится.
  case "$raw" in
    api | api/* | assets | assets/* | metrics | metrics/*)
      nginx_die "ACCESS_PATH /${raw} занят самой панелью, выберите другой"
      ;;
    p | p/*)
      # Старые установки могли выбрать /p: сохранённое значение работает, новое не принимаем.
      local saved
      saved="$(nginx_env_get ACCESS_PATH)"
      saved="${saved#/}"
      [[ "${saved%/}" == "$raw" ]] || nginx_die "ACCESS_PATH /${raw} занят страницами клиентов, выберите другой"
      ;;
  esac
  printf '/%s' "$raw"
}

nginx_access_path_suffix() {
  local access_path="$1"
  if [[ -z "$access_path" ]]; then
    printf '/'
  else
    printf '%s/' "$access_path"
  fi
}

nginx_render_subpath_template() {
  local access_path="$1"
  local backend_port="$2"
  local out
  out="$(sed \
    -e "s|__ACCESS_PATH__|${access_path}|g" \
    -e "s|__BACKEND_PORT__|${backend_port}|g" \
    "$NGINX_TEMPLATE_DIR/adminpanelaz-subpath.conf.template")"
  if ! nginx_cloudflare_proxy_enabled; then
    out="$(printf '%s\n' "$out" | sed '/include snippets\/cloudflare-realip.conf;/d')"
  fi
  if ! nginx_cloudflare_origin_lock_enabled; then
    out="$(printf '%s\n' "$out" | sed '/include snippets\/cloudflare-origin-lock.conf;/d')"
  fi
  printf '%s\n' "$out"
}

nginx_snippets_dir() {
  printf '%s' "${NGINX_SNIPPETS_DIR:-/etc/nginx/snippets}"
}

# Exported value (set by the panel when it regenerates nginx) wins; manual runs read ENV_FILE.
nginx_cloudflare_flag() {
  local key="$1" default="$2" v
  v="${!key:-}"
  if [[ -z "$v" ]]; then
    v="$(nginx_env_get "$key")"
    v="${v//[[:space:]]/}"
  fi
  printf '%s' "${v:-$default}"
}

nginx_cloudflare_proxy_enabled() {
  env_bool_is_true "$(nginx_cloudflare_flag CLOUDFLARE_PROXY_ENABLED true)"
}

nginx_cloudflare_origin_lock_enabled() {
  nginx_cloudflare_proxy_enabled || return 1
  env_bool_is_true "$(nginx_cloudflare_flag CLOUDFLARE_ORIGIN_LOCK false)"
}

nginx_realip_include_line() {
  if nginx_cloudflare_proxy_enabled; then
    printf '        include snippets/cloudflare-realip.conf;\n'
  else
    printf ''
  fi
}

nginx_origin_lock_include_line() {
  if nginx_cloudflare_origin_lock_enabled; then
    printf '        include snippets/cloudflare-origin-lock.conf;\n'
  else
    printf ''
  fi
}

nginx_ensure_cloudflare_realip_snippet() {
  local src dest dir bak_dir
  src="${NGINX_TEMPLATE_DIR}/cloudflare-realip.conf"
  dir="$(nginx_snippets_dir)"
  dest="${dir}/cloudflare-realip.conf"
  bak_dir="${NGINX_BACKUPS_DIR:-/etc/nginx/backups}"
  [[ -f "$src" ]] || nginx_die "Нет шаблона Cloudflare realip: ${src}"
  mkdir -p "$dir" "$bak_dir"
  if [[ -f "$dest" ]] && ! cmp -s "$src" "$dest"; then
    cp "$dest" "${bak_dir}/cloudflare-realip.conf.$(date +%Y%m%d%H%M%S).bak"
  fi
  cmp -s "$src" "$dest" || nginx_install_txn_remember_contents "$dest"
  cp "$src" "$dest"
  nginx_log "Snippet Cloudflare realip: ${dest}"
}

nginx_ensure_cloudflare_origin_allow_snippet() {
  local src dest dir bak_dir
  src="${NGINX_TEMPLATE_DIR}/cloudflare-origin-allow.conf"
  dir="$(nginx_snippets_dir)"
  dest="${dir}/cloudflare-origin-allow.conf"
  bak_dir="${NGINX_BACKUPS_DIR:-/etc/nginx/backups}"
  [[ -f "$src" ]] || nginx_die "Нет шаблона Cloudflare origin allow: ${src}"
  mkdir -p "$dir" "$bak_dir"
  if [[ -f "$dest" ]] && ! cmp -s "$src" "$dest"; then
    cp "$dest" "${bak_dir}/cloudflare-origin-allow.conf.$(date +%Y%m%d%H%M%S).bak"
  fi
  cmp -s "$src" "$dest" || nginx_install_txn_remember_contents "$dest"
  cp "$src" "$dest"
  nginx_log "Snippet Cloudflare origin allow: ${dest}"
}

nginx_cloudflare_origin_geo_dest() {
  printf '%s/adminpanelaz-cloudflare-origin.conf' "$(nginx_conf_d_dir)"
}

# http-level geo keyed by the TCP peer: realip rewrites $remote_addr before the access
# phase, so origin lock cannot use allow/deny in locations that also trust CF-Connecting-IP.
nginx_render_cloudflare_origin_geo() {
  local allow_file="$1"
  [[ -f "$allow_file" ]] || nginx_die "Нет Cloudflare origin allow snippet: ${allow_file}"
  printf '# AdminPanelAZ — generated from snippets/cloudflare-origin-allow.conf; do not edit.\n'
  printf 'geo $realip_remote_addr $adminpanelaz_cf_origin {\n'
  printf '    default 0;\n'
  awk '
    {
      line = $0
      sub(/#.*/, "", line)
      if (line !~ /^[[:space:]]*allow[[:space:]]+[^;[:space:]]+[[:space:]]*;[[:space:]]*$/) { next }
      split(line, parts, /[[:space:];]+/)
      addr = (parts[1] == "") ? parts[3] : parts[2]
      if (addr == "all") { next }
      printf "    %s 1;\n", addr
    }
  ' "$allow_file"
  printf '}\n'
}

nginx_ensure_cloudflare_origin_geo_conf() {
  local allow_file dest dir bak_dir tmp
  allow_file="$(nginx_snippets_dir)/cloudflare-origin-allow.conf"
  dir="$(nginx_conf_d_dir)"
  dest="$(nginx_cloudflare_origin_geo_dest)"
  bak_dir="${NGINX_BACKUPS_DIR:-/etc/nginx/backups}"
  mkdir -p "$dir" "$bak_dir"
  tmp="${dest}.tmp.$$"
  nginx_render_cloudflare_origin_geo "$allow_file" >"$tmp"
  if [[ ! -f "$dest" ]]; then
    nginx_install_txn_remember "$dest"
  elif ! cmp -s "$tmp" "$dest"; then
    cp "$dest" "${bak_dir}/adminpanelaz-cloudflare-origin.conf.$(date +%Y%m%d%H%M%S).bak"
    nginx_install_txn_remember "$dest"
  fi
  mv -f "$tmp" "$dest"
  nginx_log "Cloudflare origin geo: ${dest}"
}

nginx_ensure_cloudflare_origin_lock_snippet() {
  local src dest dir
  src="${NGINX_TEMPLATE_DIR}/cloudflare-origin-lock.conf"
  dir="$(nginx_snippets_dir)"
  dest="${dir}/cloudflare-origin-lock.conf"
  [[ -f "$src" ]] || nginx_die "Нет шаблона Cloudflare origin lock: ${src}"
  mkdir -p "$dir"
  cmp -s "$src" "$dest" || nginx_install_txn_remember_contents "$dest"
  cp "$src" "$dest"
}

# Allow list (source of truth) → conf.d geo → location-level lock snippet.
nginx_ensure_cloudflare_origin_snippets() {
  nginx_ensure_cloudflare_origin_allow_snippet
  nginx_ensure_cloudflare_origin_geo_conf
  nginx_ensure_cloudflare_origin_lock_snippet
}

# Restore <dest> from <bak>, or drop it if it did not exist before (<created>=true).
nginx_restore_file_from_backup() {
  local dest="$1" bak="$2" created="$3"
  if [[ -n "$bak" && -f "$bak" ]]; then
    mv -f "$bak" "$dest"
  elif [[ "$created" == true ]]; then
    rm -f "$dest"
  fi
}

nginx_cloudflare_snippets_apply() {
  local new_file="$1"
  local allow_file="${2:-}"
  local dir dest allow_dest geo_dest bak_dir tmp stamp
  local dest_bak="" allow_bak="" geo_bak=""
  local dest_created=false allow_created=false geo_created=false
  [[ -f "$new_file" ]] || nginx_die "Файл не найден: $new_file"
  [[ "$(id -u)" -eq 0 ]] || nginx_die "Запустите от root"
  if [[ -n "$allow_file" ]]; then
    [[ -f "$allow_file" ]] || nginx_die "Файл не найден: $allow_file"
  fi

  dir="$(nginx_snippets_dir)"
  dest="${dir}/cloudflare-realip.conf"
  allow_dest="${dir}/cloudflare-origin-allow.conf"
  geo_dest="$(nginx_cloudflare_origin_geo_dest)"
  bak_dir="${NGINX_BACKUPS_DIR:-/etc/nginx/backups}"
  stamp="$(date +%Y%m%d%H%M%S)"
  mkdir -p "$dir" "$bak_dir"

  if [[ -f "$dest" ]]; then
    dest_bak="${bak_dir}/cloudflare-realip.conf.${stamp}.bak"
    cp "$dest" "$dest_bak"
  else
    dest_created=true
  fi
  tmp="${dest}.tmp.$$"
  cp "$new_file" "$tmp"
  mv "$tmp" "$dest"

  if [[ -n "$allow_file" ]]; then
    if [[ -f "$allow_dest" ]]; then
      allow_bak="${bak_dir}/cloudflare-origin-allow.conf.${stamp}.bak"
      cp "$allow_dest" "$allow_bak"
    else
      allow_created=true
    fi
    tmp="${allow_dest}.tmp.$$"
    cp "$allow_file" "$tmp"
    mv "$tmp" "$allow_dest"

    if [[ -f "$geo_dest" ]]; then
      geo_bak="${bak_dir}/adminpanelaz-cloudflare-origin.conf.${stamp}.bak"
      cp "$geo_dest" "$geo_bak"
    else
      geo_created=true
    fi
    mkdir -p "$(dirname "$geo_dest")"
    tmp="${geo_dest}.tmp.$$"
    nginx_render_cloudflare_origin_geo "$allow_dest" >"$tmp"
    mv "$tmp" "$geo_dest"
  fi

  local failure=""
  if ! nginx -t; then
    failure="nginx -t не прошёл"
  elif ! systemctl reload nginx; then
    failure="Не удалось reload nginx"
  fi
  if [[ -n "$failure" ]]; then
    nginx_restore_file_from_backup "$dest" "$dest_bak" "$dest_created"
    if [[ -n "$allow_file" ]]; then
      nginx_restore_file_from_backup "$allow_dest" "$allow_bak" "$allow_created"
      nginx_restore_file_from_backup "$geo_dest" "$geo_bak" "$geo_created"
    fi
    nginx_die "${failure} — восстановлены предыдущие cloudflare snippets"
  fi
  nginx_log "Cloudflare realip snippet обновлён: ${dest}"
  if [[ -n "$allow_file" ]]; then
    nginx_log "Cloudflare origin allow snippet обновлён: ${allow_dest}"
    nginx_log "Cloudflare origin geo обновлён: ${geo_dest}"
  fi
}

nginx_root_panel_location_blocks() {
  local backend_port="$1"
  local upload_item upload_path upload_limit
  for upload_item in "backups/upload:210m" "awg2/restore:210m" "configs/import:12m"; do
    upload_path="${upload_item%%:*}"
    upload_limit="${upload_item##*:}"
    cat <<EOF
    # Upload keeps its own body limit; the server default stays small.
    location = /api/${upload_path} {
        client_max_body_size ${upload_limit};
$(nginx_realip_include_line)
$(nginx_origin_lock_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

EOF
  done
  cat <<EOF
    # Telegram Bot API webhook
    location ^~ /api/telegram/webhook/ {
$(nginx_realip_include_line)
$(nginx_origin_lock_include_line)

        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 60s;
        proxy_send_timeout 60s;
    }

    # Telegram Mini App — без X-Frame-Options (WebView Telegram блокируется SAMEORIGIN)
    location ^~ /api/tg-mini {
        client_max_body_size 32k;
$(nginx_realip_include_line)
$(nginx_origin_lock_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    # API, SPA, WebSocket (/api/server-monitor/ws)
    location / {
$(nginx_realip_include_line)
$(nginx_origin_lock_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
EOF
}

# Client portal host: only /p, /p/, /api/public/, /assets, /assets/ — else 404 (no admin SPA).
# Exact = /p and prefix ^~ /p/ so /password or /panel are not proxied.
nginx_portal_location_blocks() {
  local backend_port="$1"
  cat <<EOF
    location = /p {
$(nginx_realip_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
        proxy_send_timeout 120s;
    }

    location ^~ /p/ {
$(nginx_realip_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
        proxy_send_timeout 120s;
    }

    location ^~ /api/public/ {
$(nginx_realip_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
        proxy_send_timeout 120s;
    }

    location = /assets {
$(nginx_realip_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    location ^~ /assets/ {
$(nginx_realip_include_line)
        proxy_pass http://127.0.0.1:${backend_port};
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    location / {
        default_type text/plain;
        add_header Cache-Control "no-store" always;
        return 404 "Not Found";
    }
EOF
}

nginx_subpath_root_guard_blocks() {
  local access_path="$1"
  [[ -n "$access_path" ]] || return 0
  cat <<'EOF'

    # Корень и прочие пути вне подпути панели — plain 404 (без HTML nginx и без редиректа)
    location / {
        default_type text/plain;
        add_header Cache-Control "no-store" always;
        return 404 "Not Found";
    }
EOF
}

nginx_panel_location_blocks() {
  local access_path="$1"
  local backend_port="$2"
  if [[ -z "$access_path" ]]; then
    nginx_root_panel_location_blocks "$backend_port"
  else
    nginx_render_subpath_template "$access_path" "$backend_port"
    nginx_subpath_root_guard_blocks "$access_path"
  fi
}

nginx_is_our_panel_vhost_file() {
  local path="$1"
  [[ -f "$path" ]] || return 1
  grep -qE 'AdminPanelAZ —' "$path" 2>/dev/null
}

nginx_grep_vhosts_for_domain() {
  local domain="$1"
  local root="$2"
  local escaped
  [[ -n "$domain" && -n "$root" && -d "$root" ]] || return 0
  # Whole server_name token: \b would also match portal.<domain> and delete the portal vhost on repair.
  escaped="$(printf '%s' "$domain" | sed 's/[][\.*^$()+?{}|]/\\&/g')"
  grep -RslE "^[[:space:]]*server_name([[:space:]]+[^;[:space:]]+)*[[:space:]]+${escaped}([[:space:];]|$)" "$root" 2>/dev/null || true
}

# sites-enabled первым: StatusOpenVPN и др. часто кладут копию в enabled, а не symlink.
nginx_list_vhosts_for_domain() {
  local domain="$1"
  [[ -n "$domain" ]] || return 0
  {
    nginx_grep_vhosts_for_domain "$domain" "$(nginx_sites_enabled_dir)"
    nginx_grep_vhosts_for_domain "$domain" "$(nginx_sites_available_dir)"
  } | awk '!seen[$0]++'
}

nginx_is_status_openvpn_vhost_file() {
  local path="$1"
  [[ -f "$path" ]] || return 1
  if grep -qF '# Created by StatusOpenVPN' "$path" 2>/dev/null; then
    return 0
  fi
  grep -qE 'location /status/' "$path" 2>/dev/null && grep -qF 'X-Script-Name /status' "$path" 2>/dev/null
}

nginx_list_status_openvpn_vhosts_for_domain() {
  local domain="$1"
  local path
  while IFS= read -r path; do
    [[ -n "$path" && -f "$path" ]] || continue
    nginx_is_status_openvpn_vhost_file "$path" || continue
    printf '%s\n' "$path"
  done < <(nginx_grep_vhosts_for_domain "$domain" "$(nginx_sites_enabled_dir)")
}

nginx_has_status_openvpn_vhost_for_domain() {
  local domain="$1"
  nginx_list_status_openvpn_vhosts_for_domain "$domain" | grep -q .
}

nginx_list_foreign_vhosts_for_domain() {
  local domain="$1"
  local path
  while IFS= read -r path; do
    [[ -n "$path" && -f "$path" ]] || continue
    if nginx_is_our_panel_vhost_file "$path"; then
      continue
    fi
    printf '%s\n' "$path"
  done < <(nginx_list_vhosts_for_domain "$domain")
}

nginx_find_foreign_vhost_for_domain() {
  local domain="$1"
  local path
  while IFS= read -r path; do
    [[ -n "$path" ]] || continue
    printf '%s\n' "$path"
    return 0
  done < <(nginx_list_foreign_vhosts_for_domain "$domain")
  return 1
}

nginx_has_foreign_vhost_for_domain() {
  local domain="$1"
  nginx_find_foreign_vhost_for_domain "$domain" >/dev/null
}

nginx_remove_our_dedicated_sites_for_domain() {
  local domain="$1"
  local path base
  while IFS= read -r path; do
    [[ -n "$path" && -f "$path" ]] || continue
    if ! nginx_is_our_panel_vhost_file "$path"; then
      continue
    fi
    base="$(basename "$path")"
    nginx_install_txn_remember "$(nginx_sites_enabled_dir)/${base}"
    nginx_install_txn_remember "$path"
    rm -f "$(nginx_sites_enabled_dir)/${base}"
    rm -f "$path"
    nginx_log "Удалён выделенный vhost панели: ${path}"
  done < <(nginx_list_vhosts_for_domain "$domain")
}

nginx_subpath_snippet_basename() {
  local domain="$1"
  local access_path="$2"
  local domain_slug path_slug
  domain_slug="$(nginx_conf_basename "$domain")"
  path_slug="${access_path#/}"
  path_slug="${path_slug//\//_}"
  printf 'adminpanelaz-%s-%s' "$domain_slug" "$path_slug"
}

nginx_install_subpath_snippet() {
  local access_path="$1"
  local backend_port="$2"
  local domain="$3"
  local snippet_name snippet_path content
  snippet_name="$(nginx_subpath_snippet_basename "$domain" "$access_path")"
  snippet_path="$(nginx_snippets_dir)/${snippet_name}.conf"
  nginx_install_txn_remember_contents "$(nginx_privacy_log_dest)"
  nginx_ensure_privacy_log
  if [[ -n "${NGINX_PRIVACY_LOG_BAK:-}" && -f "$NGINX_PRIVACY_LOG_BAK" ]]; then
    rm -f "$NGINX_PRIVACY_LOG_BAK"
  fi
  NGINX_PRIVACY_LOG_BAK=""
  NGINX_PRIVACY_LOG_CHANGED=false
  nginx_ensure_cloudflare_realip_snippet
  nginx_ensure_cloudflare_origin_snippets
  mkdir -p "$(nginx_snippets_dir)" "$(nginx_backups_dir)"
  content="$(nginx_render_subpath_template "$access_path" "$backend_port")"
  nginx_install_txn_remember_contents "$snippet_path"
  printf '%s\n' "$content" >"$snippet_path"
  nginx_log "Snippet subpath: ${snippet_path}"
  nginx_log "Добавьте в server { } для ${domain}: include snippets/${snippet_name}.conf;"
  NGINX_SUBPATH_SNIPPET_INCLUDE="snippets/${snippet_name}.conf"
}

_nginx_integrate_subpath_into_vhost_file() {
  local target="$1"
  local include_line="$2"
  local domain="$3"
  local backup stamp
  [[ -n "$target" && -f "$target" && -n "$include_line" && -n "$domain" ]] || return 1
  if grep -qF "include ${include_line}" "$target"; then
    nginx_log "Include уже присутствует в ${target}"
    return 0
  fi
  stamp="$(date +%Y%m%d%H%M%S)"
  backup="$(nginx_backups_dir)/$(basename "$target").${stamp}.bak"
  cp "$target" "$backup"
  nginx_install_txn_remember_contents "$target"
  if ! INCLUDE_LINE="$include_line" TARGET_FILE="$target" DOMAIN_NAME="$domain" python3 - <<'PY'
import os
import re

path = os.environ["TARGET_FILE"]
include = os.environ["INCLUDE_LINE"]
domain = os.environ["DOMAIN_NAME"].lower()
text = open(path, encoding="utf-8").read()
if f"include {include}" in text:
    raise SystemExit(0)

# Comments become spaces of the same length, so offsets in code match offsets in text.
code = re.sub(r"#[^\n]*", lambda m: " " * len(m.group()), text)


def server_directives(start):
    """Top-level directives of the server block opened before start: (words, offset after ';')."""
    depth, pos, stmt = 1, start, start
    while pos < len(code) and depth:
        ch = code[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            stmt = pos + 1
        elif ch == ";" and depth == 1:
            yield code[stmt:pos].split(), pos + 1
            stmt = pos + 1
        pos += 1


for block in re.finditer(r"(?<![\w$])server\s*\{", code):
    directives = list(server_directives(block.end()))
    names = {w.lower() for words, _ in directives if words[:1] == ["server_name"] for w in words[1:]}
    if domain not in names:
        continue
    for words, end in directives:
        if words[:1] == ["listen"] and len(words) > 1 and (
            re.search(r"(^|:)443$", words[1]) or "ssl" in words[2:]
        ):
            open(path, "w", encoding="utf-8").write(text[:end] + f"\n\n    include {include};" + text[end:])
            raise SystemExit(0)
raise SystemExit(1)
PY
  then
    nginx_warn "В ${target} нет блока server для ${domain} с HTTPS — include не добавлен"
    return 1
  fi
  nginx_log "Include добавлен в ${target} (бэкап: ${backup})"
}

_nginx_assert_status_openvpn_vhost_intact() {
  local target="$1"
  [[ -f "$target" ]] || return 1
  grep -qE 'location /status/' "$target" && grep -qF 'X-Script-Name /status' "$target"
}

nginx_integrate_subpath_snippet_status_openvpn() {
  local domain="$1"
  local include_line="$2"
  local target integrated=0
  [[ -n "$domain" && -n "$include_line" ]] || return 1
  while IFS= read -r target; do
    [[ -n "$target" && -f "$target" ]] || continue
    _nginx_integrate_subpath_into_vhost_file "$target" "$include_line" "$domain" || continue
    if ! _nginx_assert_status_openvpn_vhost_intact "$target"; then
      nginx_install_txn_abort "Интеграция нарушила конфиг StatusOpenVPN (${target})"
    fi
    nginx_log "StatusOpenVPN: блок /status/ сохранён в ${target}"
    integrated=1
  done < <(nginx_list_status_openvpn_vhosts_for_domain "$domain")
  if [[ "$integrated" -eq 0 ]]; then
    nginx_warn "Не найден активный StatusOpenVPN vhost в sites-enabled для ${domain}"
    return 1
  fi
}

nginx_integrate_subpath_snippet() {
  local domain="$1"
  local include_line="$2"
  local target integrated=0
  [[ -n "$domain" && -n "$include_line" ]] || return 1
  while IFS= read -r target; do
    [[ -n "$target" && -f "$target" ]] || continue
    _nginx_integrate_subpath_into_vhost_file "$target" "$include_line" "$domain" && integrated=1
  done < <(nginx_list_foreign_vhosts_for_domain "$domain")
  if [[ "$integrated" -eq 0 ]]; then
    nginx_warn "Не найден сторонний vhost для ${domain} — добавьте include вручную: include ${include_line};"
    return 1
  fi
}

# Удалить subpath-snippet'ы панели с домена (при возврате на корень или смене пути).
nginx_cleanup_subpath_snippets_for_domain() {
  local domain="$1"
  [[ -n "$domain" ]] || return 0

  mkdir -p "$(nginx_backups_dir)"
  local target stamp backup domain_slug snippet include
  domain_slug="$(nginx_conf_basename "$domain")"
  # Имя домена в include: на одном сервере подпутём могут стоять и другие домены панели.
  include="include snippets/adminpanelaz-${domain_slug}-"
  while IFS= read -r target; do
    [[ -n "$target" && -f "$target" ]] || continue
    if ! grep -qF "$include" "$target"; then
      continue
    fi
    stamp="$(date +%Y%m%d%H%M%S)"
    backup="$(nginx_backups_dir)/$(basename "$target").${stamp}.bak"
    cp "$target" "$backup"
    nginx_install_txn_remember_contents "$target"
    # Без --follow-symlinks sed -i заменил бы симлинк sites-enabled → sites-available копией файла.
    sed -i --follow-symlinks "\\|${include}|d" "$target"
    nginx_log "Удалён subpath include из ${target} (бэкап: ${backup})"
  done < <(grep -Rsl "server_name" "$(nginx_sites_enabled_dir)" "$(nginx_sites_available_dir)" 2>/dev/null || true)

  shopt -s nullglob
  for snippet in "$(nginx_snippets_dir)"/adminpanelaz-"${domain_slug}"-*.conf; do
    nginx_install_txn_remember "$snippet"
    rm -f "$snippet"
    nginx_log "Удалён snippet: ${snippet}"
  done
  shopt -u nullglob
}

nginx_subpath_integrate_enabled() {
  [[ "${NGINX_SUBPATH_INTEGRATE:-}" == "true" || "${NGINX_SUBPATH_INTEGRATE:-}" == "1" ]]
}

# Подпуть на домене с чужим сайтом: snippet панели вместо выделенного vhost (0 — установлен).
# 1 — нужен выделенный vhost. Вызывается в условии if: сама функция и всё, что она вызывает,
# должны быть в этой библиотеке — install.sh подключает только её, а «command not found» в if
# молча выбрал бы выделенный vhost.
nginx_finalize_nginx_site() {
  local domain="$1"
  local backend_port="$2"
  local access_path
  access_path="$(nginx_normalize_access_path "${ACCESS_PATH:-}")"
  nginx_cleanup_subpath_snippets_for_domain "$domain"
  if [[ -n "$access_path" ]] && nginx_has_foreign_vhost_for_domain "$domain"; then
    nginx_remove_our_dedicated_sites_for_domain "$domain"
    nginx_install_subpath_snippet "$access_path" "$backend_port" "$domain"
    if nginx_subpath_integrate_enabled; then
      if nginx_has_status_openvpn_vhost_for_domain "$domain"; then
        nginx_integrate_subpath_snippet_status_openvpn "$domain" "${NGINX_SUBPATH_SNIPPET_INCLUDE:-}" || \
          nginx_install_txn_abort "Не удалось встроить snippet в StatusOpenVPN vhost ${domain}"
      else
        nginx_integrate_subpath_snippet "$domain" "${NGINX_SUBPATH_SNIPPET_INCLUDE:-}" || \
          nginx_install_txn_abort "Не удалось встроить snippet панели в vhost ${domain}"
      fi
    else
      nginx_warn "Snippet создан (${NGINX_SUBPATH_SNIPPET_INCLUDE:-}) — включите интеграцию в панели или добавьте include вручную"
    fi
    nginx -t || nginx_install_txn_abort "nginx -t не прошёл после встраивания snippet (vhost ${domain}, snippet панели, snippets Cloudflare)"
    nginx_install_txn_commit
    systemctl reload nginx || nginx_die "Не удалось перезагрузить nginx"
    return 0
  fi
  return 1
}

nginx_check_render_inputs() {
  local domain="$1" ssl_cert="${2:-}" ssl_key="${3:-}"
  if ! nginx_is_safe_host "$domain"; then
    nginx_warn "Недопустимый домен для vhost: ${domain//$'\n'/\\n}"
    return 1
  fi
  local path
  for path in "$ssl_cert" "$ssl_key"; do
    if [[ -n "$path" ]] && ! nginx_is_safe_file_path "$path"; then
      nginx_warn "Недопустимый путь сертификата для vhost: ${path//$'\n'/\\n}"
      return 1
    fi
  done
}

nginx_render_template() {
  local template="$1"
  local domain="$2"
  local backend_port="$3"
  local ssl_cert="${4:-}"
  local ssl_key="${5:-}"
  local https_port="${6:-443}"
  local http_port="${7:-80}"
  local https_redirect_suffix access_path panel_blocks rendered
  nginx_check_render_inputs "$domain" "$ssl_cert" "$ssl_key" || return 1
  nginx_ensure_cloudflare_realip_snippet
  nginx_ensure_cloudflare_origin_snippets
  https_redirect_suffix="$(nginx_https_redirect_suffix "$https_port")"
  access_path="$(nginx_normalize_access_path "${ACCESS_PATH:-}")"
  panel_blocks="$(nginx_panel_location_blocks "$access_path" "$backend_port")"
  rendered="$(sed \
    -e "s|__DOMAIN__|${domain}|g" \
    -e "s|__BACKEND_PORT__|${backend_port}|g" \
    -e "s|__HTTPS_PORT__|${https_port}|g" \
    -e "s|__HTTPS_REDIRECT_SUFFIX__|${https_redirect_suffix}|g" \
    -e "s|__HTTP_PORT__|${http_port}|g" \
    -e "s|__SSL_CERT__|${ssl_cert}|g" \
    -e "s|__SSL_KEY__|${ssl_key}|g" \
    "$template")" || { nginx_warn "Не удалось сформировать vhost из $template"; return 1; }
  [[ -n "$rendered" ]] || { nginx_warn "Пустой vhost из $template"; return 1; }
  PANEL_BLOCKS="$panel_blocks" RENDERED="$rendered" python3 - <<'PY'
import os
print(os.environ["RENDERED"].replace("__PANEL_LOCATION_BLOCKS__", os.environ["PANEL_BLOCKS"]), end="")
PY
}

# Файлы с блоком server, кроме файлов панели и стандартной заглушки default. Список берётся
# из nginx -T: сайты бывают и в conf.d, и в любых include, а не только в sites-enabled.
nginx_count_other_enabled_sites() {
  local domain="$1"
  local count=0
  local base=""
  [[ -n "$domain" ]] && base="$(nginx_conf_basename "$domain")"
  local -a files=()
  mapfile -t files < <(nginx -T 2>/dev/null | sed -n 's/^# configuration file \(.*\):$/\1/p')
  if ((${#files[@]} == 0)); then
    files=("$(nginx_sites_enabled_dir)"/* "$(nginx_conf_d_dir)"/*.conf)
  fi
  local path name
  for path in "${files[@]}"; do
    [[ -f "$path" ]] || continue
    name="$(basename "$path")"
    [[ -n "$base" && "$name" == "$base" ]] && nginx_is_our_panel_vhost_file "$path" && continue
    case "$name" in
      default | default.conf | adminpanelaz-* | 00-adminpanelaz-*) continue ;;
    esac
    sed 's/#.*//' "$path" | grep -Eq '(^|[[:space:];{}])server([[:space:]]*\{|[[:space:]]*$)' || continue
    count=$((count + 1))
  done
  printf '%s' "$count"
}

# Убрать vhost панели и остановить nginx, если других сайтов нет.
# Редирект 443 → uvicorn больше не создаём — в режиме uvicorn панель слушает сама.
nginx_disable_for_direct_publish() {
  local domain="${1:-}" portal

  nginx_retire_site "$domain" || true
  # Портал публикует только nginx: оставленный vhost проксировал бы на порт, где панель уже отвечает иначе,
  # и считался бы чужим сайтом, из-за которого nginx не останавливается.
  portal="$(nginx_normalize_host "$(nginx_env_get PORTAL_DOMAIN)")"
  if [[ -n "$portal" && "$portal" != "$domain" ]]; then
    nginx_conf_paths "$portal"
    if nginx_is_our_panel_vhost_file "$NGINX_CONF_FILE"; then
      nginx_retire_site "$portal" || true
      nginx_warn "Сайт клиентского портала ${portal} отключён вместе с nginx: ссылки портала не открываются. Верните публикацию через nginx и настройте портал заново на странице «Подписка»"
    fi
  fi
  # В режиме uvicorn панель сама слушает HTTPS-порт: сервер по умолчанию nginx занял бы его.
  nginx_remove_default_deny

  command -v nginx >/dev/null 2>&1 || return 0

  local other
  other="$(nginx_count_other_enabled_sites "$domain")"
  if [[ "${other:-0}" -gt 0 ]]; then
    nginx -t >/dev/null 2>&1 && systemctl reload nginx >/dev/null 2>&1 || true
    nginx_warn "Nginx оставлен запущенным: на сервере есть другие сайты (${other}). Панель — напрямую на своём порту."
    return 0
  fi

  systemctl stop nginx 2>/dev/null || true
  systemctl disable nginx 2>/dev/null || true
  nginx_log "Nginx остановлен (публикация без reverse proxy)"
}

nginx_set_publish_mode() {
  local mode="$1"
  [[ -n "$mode" ]] || return 0
  nginx_env_set PUBLISH_MODE "$mode"
}

nginx_update_cors_for_domain() {
  local domain="$1"
  local scheme="${2:-https}"
  local https_public_port="${3:-$(nginx_env_get HTTPS_PUBLIC_PORT)}"
  https_public_port="${https_public_port:-443}"
  local public_host
  public_host="$(nginx_public_origin_host "$domain" "$https_public_port")"
  local backend_port
  backend_port="$(nginx_env_get BACKEND_PORT)"
  backend_port="${backend_port:-8000}"
  local origins="http://127.0.0.1:${backend_port},http://localhost:${backend_port}"
  origins+=",${scheme}://${public_host}"
  origins+=",http://127.0.0.1:5173,http://localhost:5173"
  nginx_env_set CORS_ORIGINS "$origins"
}

nginx_clear_app_ssl_env() {
  nginx_env_unset USE_HTTPS
  nginx_env_unset SSL_CERT
  nginx_env_unset SSL_KEY
}

nginx_update_cors_for_direct_https() {
  local domain="$1"
  local https_port="${2:-443}"
  local public_host
  public_host="$(nginx_public_origin_host "$domain" "$https_port")"
  local origins="https://${public_host}"
  origins+=",http://127.0.0.1:${https_port},http://localhost:${https_port}"
  origins+=",http://127.0.0.1:5173,http://localhost:5173"
  nginx_env_set CORS_ORIGINS "$origins"
}

nginx_apply_behind_proxy_env() {
  local domain="$1"
  local backend_port="$2"
  local scheme="${3:-https}"
  local https_public_port="${4:-${HTTPS_PUBLIC_PORT:-443}}"
  local http_acme_port="${5:-${HTTP_ACME_PORT:-80}}"

  nginx_clear_app_ssl_env
  nginx_env_set BACKEND_HOST "127.0.0.1"
  nginx_env_set BACKEND_PORT "$backend_port"
  nginx_env_set DOMAIN "$domain"
  nginx_env_set BEHIND_NGINX "true"
  nginx_env_set HTTPS_PUBLIC_PORT "$https_public_port"
  nginx_env_set HTTP_ACME_PORT "$http_acme_port"
  # Адрес своего прокси перед сервером, заданный владельцем, сохраняем.
  local trusted
  trusted="$(nginx_env_get TRUSTED_PROXY_IPS)"
  trusted="${trusted//[[:space:]]/}"
  [[ ",${trusted}," == *",127.0.0.1,"* ]] || trusted="127.0.0.1${trusted:+,$trusted}"
  nginx_env_set TRUSTED_PROXY_IPS "$trusted"
  nginx_env_set FORWARDED_ALLOW_IPS "127.0.0.1"
  nginx_env_set REFRESH_TOKEN_COOKIE_SECURE "true"
  nginx_env_set ENFORCE_HTTPS "true"
  local normalized_access_path
  normalized_access_path="$(nginx_normalize_access_path "${ACCESS_PATH:-}")"
  if [[ -n "$normalized_access_path" ]]; then
    nginx_env_set ACCESS_PATH "$normalized_access_path"
  else
    nginx_env_unset ACCESS_PATH
  fi
  nginx_update_cors_for_domain "$domain" "$scheme" "$https_public_port"
}

nginx_apply_direct_https_env() {
  local domain="$1"
  local backend_port="$2"
  local ssl_cert="$3"
  local ssl_key="$4"
  local enforce_https="${5:-true}"

  nginx_env_set BACKEND_HOST "0.0.0.0"
  nginx_env_set BACKEND_PORT "$backend_port"
  nginx_env_set DOMAIN "$domain"
  nginx_env_set BEHIND_NGINX "false"
  nginx_env_set USE_HTTPS "true"
  nginx_env_set SSL_CERT "$ssl_cert"
  nginx_env_set SSL_KEY "$ssl_key"
  nginx_env_set HTTPS_PUBLIC_PORT "$backend_port"
  nginx_env_unset HTTP_ACME_PORT
  nginx_env_unset TRUSTED_PROXY_IPS
  nginx_env_unset FORWARDED_ALLOW_IPS
  nginx_env_set REFRESH_TOKEN_COOKIE_SECURE "true"
  if [[ "$enforce_https" == "true" ]]; then
    nginx_env_set ENFORCE_HTTPS "true"
  else
    nginx_env_unset ENFORCE_HTTPS
  fi
  nginx_env_unset ACCESS_PATH
  nginx_update_cors_for_direct_https "$domain" "$backend_port"
}

nginx_apply_direct_http_env() {
  local backend_port="$1"
  nginx_clear_app_ssl_env
  nginx_env_set BACKEND_HOST "0.0.0.0"
  nginx_env_set BACKEND_PORT "$backend_port"
  nginx_env_unset DOMAIN
  nginx_env_set BEHIND_NGINX "false"
  nginx_env_unset HTTPS_PUBLIC_PORT
  nginx_env_unset HTTP_ACME_PORT
  nginx_env_unset TRUSTED_PROXY_IPS
  nginx_env_unset FORWARDED_ALLOW_IPS
  nginx_env_unset ENFORCE_HTTPS
  nginx_env_unset REFRESH_TOKEN_COOKIE_SECURE
  nginx_env_unset ACCESS_PATH
  nginx_set_publish_mode "http_direct"
}

nginx_remove_all_vhosts_for_domain() {
  local domain="$1"
  [[ -n "$domain" ]] || return 0

  mkdir -p "$(nginx_backups_dir)"
  local path stamp backup base
  declare -A seen=()
  while IFS= read -r path; do
    [[ -n "$path" && -f "$path" ]] || continue
    [[ -n "${seen[$path]:-}" ]] && continue
    seen[$path]=1
    stamp="$(date +%Y%m%d%H%M%S)"
    backup="$(nginx_backups_dir)/$(basename "$path").repair.${stamp}.bak"
    cp "$path" "$backup"
    nginx_log "Бэкап vhost: ${backup}"
    base="$(basename "$path")"
    nginx_install_txn_remember "$path"
    nginx_install_txn_remember "$(nginx_sites_enabled_dir)/${base}"
    nginx_install_txn_remember "$(nginx_sites_available_dir)/${base}"
    rm -f "$path" "$(nginx_sites_enabled_dir)/${base}" "$(nginx_sites_available_dir)/${base}"
    nginx_log "Удалён vhost: ${path}"
  done < <(nginx_list_vhosts_for_domain "$domain")
}

# nginx_vhost_ssl_value <ssl_certificate|ssl_certificate_key> <файл vhost> — первое значение директивы.
nginx_vhost_ssl_value() {
  sed -n "s/^[[:space:]]*$1[[:space:]]\{1,\}\([^;[:space:]]\{1,\}\);.*/\1/p" "$2" | sed -n 1p
}

# Сертификат из файла vhost, если оба файла на месте. Для nginx_custom это единственное место, где записан
# путь: режим nginx убирает SSL_CERT/SSL_KEY из .env, чтобы панель не включила HTTPS у себя.
nginx_use_vhost_ssl_paths() {
  local file="$1" cert key
  [[ -f "$file" ]] || return 1
  cert="$(nginx_vhost_ssl_value ssl_certificate "$file")"
  key="$(nginx_vhost_ssl_value ssl_certificate_key "$file")"
  [[ -n "$cert" && -n "$key" && -f "$cert" && -f "$key" ]] || return 1
  NGINX_SSL_CERT="$cert"
  NGINX_SSL_KEY="$key"
}

# Вызывать до удаления vhost'ов домена: сертификат берётся и из них.
# shellcheck disable=SC2034 # NGINX_SSL_CERT / NGINX_SSL_KEY читает вызывающий (nginx-repair.sh)
nginx_resolve_panel_ssl_cert_paths() {
  local domain="$1"
  local le_cert le_key cert key path mode
  le_cert="$(nginx_letsencrypt_dir)/live/${domain}/fullchain.pem"
  le_key="$(nginx_letsencrypt_dir)/live/${domain}/privkey.pem"
  mode="$(nginx_env_get PUBLISH_MODE)"

  # Действующий сайт панели важнее: в nginx_custom его сертификат нельзя подменять найденным рядом.
  if [[ -n "$mode" && "$mode" != nginx_le ]]; then
    nginx_conf_paths "$domain"
    if nginx_is_our_panel_vhost_file "$NGINX_CONF_FILE" && nginx_use_vhost_ssl_paths "$NGINX_CONF_FILE"; then
      return 0
    fi
  fi

  if [[ -f "$le_cert" && -f "$le_key" ]]; then
    NGINX_SSL_CERT="$le_cert"
    NGINX_SSL_KEY="$le_key"
    return 0
  fi

  cert="$(nginx_env_get SSL_CERT)"
  key="$(nginx_env_get SSL_KEY)"
  if [[ -n "$cert" && -n "$key" && -f "$cert" && -f "$key" ]]; then
    NGINX_SSL_CERT="$cert"
    NGINX_SSL_KEY="$key"
    return 0
  fi

  while IFS= read -r path; do
    nginx_use_vhost_ssl_paths "$path" || continue
    if nginx_is_our_panel_vhost_file "$path" || nginx_cert_covers_host "$NGINX_SSL_CERT" "$domain"; then
      return 0
    fi
  done < <(nginx_list_vhosts_for_domain "$domain")

  if [[ -f "$NGINX_SELF_SIGNED_CERT" && -f "$NGINX_SELF_SIGNED_KEY" ]]; then
    NGINX_SSL_CERT="$NGINX_SELF_SIGNED_CERT"
    NGINX_SSL_KEY="$NGINX_SELF_SIGNED_KEY"
    return 0
  fi

  return 1
}

nginx_install_dedicated_panel_vhost() {
  local domain="$1"
  local backend_port="$2"
  local ssl_cert="$3"
  local ssl_key="$4"
  local https_port="${5:-443}"
  local http_port="${6:-80}"
  local conf

  nginx_ensure_cloudflare_realip_snippet
  nginx_ensure_cloudflare_origin_snippets
  conf="$(nginx_render_template \
    "$NGINX_TEMPLATE_DIR/adminpanelaz.conf.template" \
    "$domain" "$backend_port" "$ssl_cert" "$ssl_key" "$https_port" "$http_port")" || return 1
  nginx_install_site "$conf" "$domain"
}

nginx_default_deny_basename() {
  printf '%s' "00-adminpanelaz-default-deny"
}

nginx_version_at_least() {
  local want="$1" version_output="$2" have
  have="$(printf '%s' "$version_output" | sed -n 's|.*nginx/\([0-9][0-9.]*\).*|\1|p' | head -1)"
  [[ -n "$have" ]] || return 1
  [[ "$(printf '%s\n%s\n' "$want" "$have" | sort -V | head -1)" == "$want" ]]
}

# nginx_render_default_deny <HTTP listen через пробел|""> <HTTPS listen через пробел|""> <вывод nginx -v>
nginx_render_default_deny() {
  local http_listens="$1" https_listens="$2" version_output="$3" listen
  printf '# AdminPanelAZ: запросы по IP сервера и к чужим именам не доходят до панели.\n'
  if [[ -n "$http_listens" ]]; then
    printf 'server {\n'
    for listen in $http_listens; do
      printf '    listen %s default_server;\n' "$listen"
    done
    printf '    server_name _;\n    return 444;\n}\n'
  fi
  if [[ -n "$https_listens" ]]; then
    printf 'server {\n'
    for listen in $https_listens; do
      printf '    listen %s ssl default_server;\n' "$listen"
    done
    printf '    server_name _;\n'
    if nginx_version_at_least 1.19.4 "$version_output"; then
      printf '    ssl_reject_handshake on;\n'
    else
      printf '    ssl_certificate %s;\n    ssl_certificate_key %s;\n    return 444;\n' \
        "$(nginx_default_deny_cert)" "$(nginx_default_deny_key)"
    fi
    printf '}\n'
  fi
}

nginx_default_deny_cert() {
  printf '%s' "${NGINX_DEFAULT_DENY_CERT:-/etc/ssl/certs/adminpanelaz-default-deny.crt}"
}

nginx_default_deny_key() {
  printf '%s' "${NGINX_DEFAULT_DENY_KEY:-/etc/ssl/private/adminpanelaz-default-deny.key}"
}

nginx_default_deny_cert_ready() {
  [[ -s "$(nginx_default_deny_cert)" && -s "$(nginx_default_deny_key)" ]]
}

nginx_ensure_default_deny_cert() {
  local cert key
  cert="$(nginx_default_deny_cert)"
  key="$(nginx_default_deny_key)"
  nginx_default_deny_cert_ready && return 0
  nginx_publish_record contents "$cert" "$key"
  mkdir -p "$(dirname "$cert")" "$(dirname "$key")"
  (umask 077 && openssl req -x509 -nodes -days 3650 -newkey rsa:2048 -subj "/CN=invalid" \
    -keyout "$key" -out "$cert" >/dev/null 2>&1)
}

# Файлы конфигурации в порядке загрузки: по nginx -T, иначе как в nginx.conf Debian — conf.d, затем sites-enabled.
nginx_loaded_conf_files() {
  local files path
  files="$(nginx -T 2>/dev/null | sed -n 's/^# configuration file \(.*\):$/\1/p' || true)"
  if [[ -z "$files" ]]; then
    files="$(printf '%s\n' "$(nginx_conf_d_dir)"/*.conf "$(nginx_sites_enabled_dir)"/*)"
  fi
  while IFS= read -r path; do
    [[ -f "$path" ]] && printf '%s\n' "$path"
  done <<<"$files"
  return 0
}

# nginx_conf_listens <файл> → «порт ssl|plain default|- адрес» на каждую директиву listen.
nginx_conf_listens() {
  sed 's/#.*//' "$1" | tr ';{}' '\n\n\n' | awk '
    $1 == "listen" {
      addr = $2
      port = addr
      sub(/.*:/, "", port)
      if (port !~ /^[0-9]+$/) next
      ssl = "plain"; def = "-"
      for (i = 3; i <= NF; i++) {
        if ($i == "ssl") ssl = "ssl"
        if ($i == "default_server" || $i == "default") def = "default"
      }
      print port, ssl, def, addr
    }'
}

# IP в server_name: клиент по IP не шлёт SNI, TLS-рукопожатие достаётся серверу по умолчанию.
nginx_conf_has_ip_server_name() {
  sed 's/#.*//' "$1" | tr ';{}' '\n\n\n' | awk '
    $1 == "server_name" {
      for (i = 2; i <= NF; i++)
        if ($i ~ /^[0-9]+(\.[0-9]+)+$/ || $i ~ /^\[?[0-9a-fA-F]*:[0-9a-fA-F:.]*\]?$/) found = 1
    }
    END { exit !found }'
}

# Файл панели или портала: шаблоны начинаются с «# AdminPanelAZ»; только что записанный vhost — тоже свой.
nginx_conf_is_panel_owned() {
  local path="$1"
  [[ -n "${NGINX_CONF_FILE:-}" && "$(basename "$path")" == "$(basename "$NGINX_CONF_FILE")" ]] && return 0
  head -n 1 "$path" 2>/dev/null | grep -q '^#.*AdminPanelAZ'
}

# NGINX_DEFAULT_DENY=0: свой reverse proxy перед сервером подключается по IP без SNI — сервер по умолчанию его отрежет.
nginx_default_deny_enabled() {
  env_bool_is_true "$(nginx_cloudflare_flag NGINX_DEFAULT_DENY true)"
}

nginx_remove_default_deny() {
  local base
  base="$(nginx_default_deny_basename)"
  nginx_publish_record file "$(nginx_sites_enabled_dir)/${base}" "$(nginx_sites_available_dir)/${base}"
  rm -f "$(nginx_sites_enabled_dir)/${base}" "$(nginx_sites_available_dir)/${base}"
}

# Без сервера по умолчанию nginx отдаёт запросы по голому IP первому vhost'у на порту.
# Сервер по умолчанию нужен только на портах, где этот первый vhost — панель или портал:
# иначе по IP и так отвечает чужой сайт, и менять его поведение нельзя.
# nginx_default_deny_plan → строка на каждый порт панели или портала, по возрастанию порта:
#   «порт plain|ssl install адрес…» — ставить сервер по умолчанию на эти listen;
#   «порт plain|ssl skip existing_default_server|foreign_first|ip_server_name» — порт не трогать;
#   «порт ssl skip no_cert» — только после nginx_default_deny_plan_cert_fallback.
nginx_default_deny_plan() {
  local base path owned has_ip port kind def addr
  local -A first=() has_default=() our_kind=() ip_name=() listens=() seen=()
  base="$(nginx_default_deny_basename)"

  while IFS= read -r path; do
    [[ "$(basename "$path")" == "$base" ]] && continue
    owned=false
    has_ip=false
    nginx_conf_is_panel_owned "$path" && owned=true
    nginx_conf_has_ip_server_name "$path" && has_ip=true
    while read -r port kind def addr; do
      [[ -n "${first[$port]:-}" ]] || first[$port]="$owned"
      [[ "$def" == default ]] && has_default[$port]=1
      [[ "$has_ip" == true ]] && ip_name[$port]=1
      [[ "$owned" == true ]] || continue
      our_kind[$port]="$kind"
      if [[ -z "${seen[$addr]:-}" ]]; then
        seen[$addr]=1
        listens[$port]+="${listens[$port]:+ }${addr}"
      fi
    done < <(nginx_conf_listens "$path")
  done < <(nginx_loaded_conf_files)

  while read -r port; do
    [[ -n "$port" ]] || continue
    kind="${our_kind[$port]}"
    if [[ -n "${has_default[$port]:-}" ]]; then
      printf '%s %s skip existing_default_server\n' "$port" "$kind"
    elif [[ "${first[$port]}" != true ]]; then
      printf '%s %s skip foreign_first\n' "$port" "$kind"
    elif [[ "$kind" == ssl && -n "${ip_name[$port]:-}" ]]; then
      printf '%s %s skip ip_server_name\n' "$port" "$kind"
    else
      printf '%s %s install %s\n' "$port" "$kind" "${listens[$port]}"
    fi
  done < <(printf '%s\n' "${!our_kind[@]}" | sort -n)
}

# nginx_default_deny_plan_cert_fallback <план> <вывод nginx -v>: nginx < 1.19.4 без сертификата-заглушки
# не может отклонить рукопожатие — HTTPS-порты из install переходят в «skip no_cert», как при установке,
# когда сертификат создать не удалось.
nginx_default_deny_plan_cert_fallback() {
  local plan="$1" version_output="$2" port kind action rest
  if nginx_version_at_least 1.19.4 "$version_output" || nginx_default_deny_cert_ready; then
    [[ -n "$plan" ]] && printf '%s\n' "$plan"
    return 0
  fi
  while read -r port kind action rest; do
    [[ -n "$port" ]] || continue
    if [[ "$kind" == ssl && "$action" == install ]]; then
      printf '%s ssl skip no_cert\n' "$port"
    else
      printf '%s %s %s %s\n' "$port" "$kind" "$action" "$rest"
    fi
  done <<<"$plan"
}

# nginx_default_deny_plan_listens <план> <plain|ssl> → listen-адреса через пробел для сервера по умолчанию
nginx_default_deny_plan_listens() {
  local plan="$1" want="$2" port kind action rest out=""
  while read -r port kind action rest; do
    [[ "$action" == install && "$kind" == "$want" ]] && out+="${out:+ }${rest}"
  done <<<"$plan"
  printf '%s' "$out"
}

# nginx_default_deny_expected_conf <план> <вывод nginx -v> → что nginx_install_default_deny запишет сейчас
nginx_default_deny_expected_conf() {
  nginx_render_default_deny "$(nginx_default_deny_plan_listens "$1" plain)" \
    "$(nginx_default_deny_plan_listens "$1" ssl)" "$2"
}

# Ошибка здесь не должна ломать публикацию: default-deny откатывается, панель остаётся.
nginx_install_default_deny() {
  local base conf_file enabled_link version_output conf plan port kind action rest
  local http_listens https_listens
  base="$(nginx_default_deny_basename)"
  conf_file="$(nginx_sites_available_dir)/${base}"
  enabled_link="$(nginx_sites_enabled_dir)/${base}"

  if ! nginx_default_deny_enabled; then
    nginx_remove_default_deny
    nginx_log "NGINX_DEFAULT_DENY=0 — сервер по умолчанию не ставится, панель открывается и по IP сервера"
    return 0
  fi

  plan="$(nginx_default_deny_plan)"
  while read -r port kind action rest; do
    [[ "$action" == skip ]] || continue
    case "$rest" in
      existing_default_server)
        nginx_warn "На порту ${port} уже есть default_server — сервер по умолчанию панели не ставится" ;;
      foreign_first)
        nginx_log "Порт ${port}: первым объявлен чужой сайт — он отвечает по IP, сервер по умолчанию не ставится" ;;
      ip_server_name)
        nginx_log "Порт ${port}: панель или другой сайт открывается по IP — HTTPS-сервер по умолчанию не ставится" ;;
    esac
  done <<<"$plan"
  http_listens="$(nginx_default_deny_plan_listens "$plan" plain)"
  https_listens="$(nginx_default_deny_plan_listens "$plan" ssl)"

  if [[ -z "$http_listens" && -z "$https_listens" ]]; then
    nginx_remove_default_deny
    return 0
  fi

  version_output="$(nginx -v 2>&1 || true)"
  if [[ -n "$https_listens" ]] && ! nginx_version_at_least 1.19.4 "$version_output"; then
    if ! nginx_ensure_default_deny_cert; then
      nginx_warn "Не удалось создать сертификат для сервера по умолчанию — HTTPS по IP не закрыт"
      https_listens=""
      if [[ -z "$http_listens" ]]; then
        nginx_remove_default_deny
        return 0
      fi
    fi
  fi
  conf="$(nginx_render_default_deny "$http_listens" "$https_listens" "$version_output")"
  nginx_publish_record_site "$conf_file" "$enabled_link"
  if ! printf '%s\n' "$conf" 2>/dev/null >"$conf_file" || ! ln -sf "$conf_file" "$enabled_link"; then
    nginx_remove_default_deny
    nginx_warn "Не удалось записать ${conf_file} — панель может открываться по IP сервера"
    return 0
  fi
  if ! nginx -t >/dev/null 2>&1; then
    nginx_remove_default_deny
    nginx_warn "Сервер по умолчанию не прошёл nginx -t — убран; панель может открываться по IP сервера"
    return 0
  fi
  nginx_log "Запросы по IP сервера и к чужим именам отклоняются (${base})"
}

# Undo a failed install: never leave a broken site enabled (would block nginx after reboot/reload).
nginx_rollback_site_install() {
  local bak="${1:-}"
  local created_enabled="${2:-false}"

  rm -f "$NGINX_ENABLED_LINK"
  if [[ -n "$bak" && -f "$bak" ]]; then
    mv -f "$bak" "$NGINX_CONF_FILE"
    if [[ "$created_enabled" != "true" ]]; then
      ln -sf "$NGINX_CONF_FILE" "$NGINX_ENABLED_LINK"
    fi
  else
    rm -f "$NGINX_CONF_FILE"
  fi
  nginx_rollback_server_names_hash
  nginx_rollback_privacy_log
  nginx_install_txn_rollback
}

nginx_install_site() {
  local conf_content="$1"
  local domain="$2"
  local reload_only="${3:-false}"
  local bak=""
  local created_enabled=false
  local enabled_dir available_dir

  if [[ -z "${conf_content//[[:space:]]/}" ]]; then
    nginx_warn "Пустая конфигурация vhost для ${domain}: установка отменена"
    return 1
  fi
  nginx_ensure_server_names_hash
  nginx_ensure_privacy_log
  nginx_conf_paths "$domain"
  available_dir="$(nginx_sites_available_dir)"
  enabled_dir="$(nginx_sites_enabled_dir)"
  mkdir -p "$available_dir" "$enabled_dir"

  if [[ -n "${APAZ_PUBLISH_JOURNAL:-}" ]]; then
    local site
    for site in "$NGINX_CONF_FILE" "$NGINX_ENABLED_LINK"; do
      if [[ -e "$site" ]] && ! nginx_is_our_panel_vhost_file "$site"; then
        nginx_die "Файл сайта ${site} принадлежит не панели"
      fi
    done
  fi
  nginx_publish_record_site "$NGINX_CONF_FILE" "$NGINX_ENABLED_LINK"
  if [[ -f "$NGINX_CONF_FILE" ]]; then
    bak="${NGINX_CONF_FILE}.apaz-install.bak.$$"
    cp -a "$NGINX_CONF_FILE" "$bak"
  fi
  if [[ ! -e "$NGINX_ENABLED_LINK" && ! -L "$NGINX_ENABLED_LINK" ]]; then
    created_enabled=true
  fi

  printf '%s\n' "$conf_content" >"$NGINX_CONF_FILE"
  ln -sf "$NGINX_CONF_FILE" "$NGINX_ENABLED_LINK"
  # Стандартный default мешает: на корне домена показывается «Welcome to nginx».
  if nginx_enabled_default_is_stock; then
    nginx_install_txn_remember "${enabled_dir}/default"
    rm -f "${enabled_dir}/default"
  fi

  if ! nginx -t; then
    nginx_rollback_site_install "$bak" "$created_enabled"
    nginx_die "nginx -t не прошёл (конфиг: $NGINX_CONF_FILE) — изменения откатаны"
  fi
  [[ -n "$bak" && -f "$bak" ]] && rm -f "$bak"
  nginx_cleanup_server_names_hash_bak
  nginx_cleanup_privacy_log_bak
  nginx_install_txn_commit
  nginx_install_default_deny

  systemctl enable nginx >/dev/null 2>&1 || true
  # Config already passed nginx -t — leave it enabled even if reload/restart fails
  # (operators can start nginx later; do not re-introduce a stale/missing vhost).
  if [[ "$reload_only" == "true" ]]; then
    systemctl reload nginx || nginx_die "Не удалось перезагрузить nginx"
  else
    systemctl restart nginx || nginx_die "Не удалось запустить nginx"
  fi
}

PORT80_NAT_RULES=()

# Правила NAT PREROUTING для порта 80 на внешнем интерфейсе перехватили бы запросы
# Let's Encrypt к certbot standalone. Снимаются и возвращаются только они, одной транзакцией
# iptables-restore --noflush: полный откат снимка iptables стёр бы правила, добавленные
# за время certbot (fail2ban, VPN, docker). Элемент PORT80_NAT_RULES: "<позиция> <правило>".
nginx_temp_clear_port80_nat() {
  PORT80_NAT_RULES=()
  command -v iptables >/dev/null 2>&1 || return 0
  local iface line entry pos=0
  iface="$(ip route 2>/dev/null | awk '$1 == "default" {for (i = 2; i < NF; i++) if ($i == "dev") {print $(i + 1); exit}}')"
  [[ -n "$iface" ]] || return 0
  while IFS= read -r line; do
    [[ "$line" == "-A PREROUTING "* ]] || continue
    pos=$((pos + 1))
    [[ " $line " == *" -i ${iface} "* && " $line " == *" -p tcp "* && " $line " == *" --dport 80 "* ]] || continue
    PORT80_NAT_RULES+=("${pos} ${line#-A PREROUTING }")
  done < <(iptables -t nat -S PREROUTING 2>/dev/null)
  ((${#PORT80_NAT_RULES[@]} > 0)) || return 0
  nginx_publish_record nat "${PORT80_NAT_RULES[@]}"
  if ! {
    echo "*nat"
    for entry in "${PORT80_NAT_RULES[@]}"; do
      echo "-D PREROUTING ${entry#* }"
    done
    echo "COMMIT"
  } | iptables-restore --noflush; then
    nginx_warn "Не удалось снять правила NAT для порта 80 — certbot может не пройти проверку"
    nginx_publish_record nat
    PORT80_NAT_RULES=()
    return 0
  fi
  nginx_log "Временно сняты правила NAT для порта 80: ${#PORT80_NAT_RULES[@]}"
}

nginx_restore_port80_nat() {
  ((${#PORT80_NAT_RULES[@]} > 0)) || return 0
  local current entry pos rule len
  local -a lines=()
  current="$(iptables -t nat -S PREROUTING 2>/dev/null || true)"
  len="$(grep -c '^-A PREROUTING ' <<<"$current" || true)"
  for entry in "${PORT80_NAT_RULES[@]}"; do
    pos="${entry%% *}"
    rule="${entry#* }"
    grep -qxF -- "-A PREROUTING ${rule}" <<<"$current" && continue
    ((pos <= len + 1)) || pos=$((len + 1))
    lines+=("-I PREROUTING ${pos} ${rule}")
    len=$((len + 1))
  done
  if ((${#lines[@]} > 0)) && ! printf '*nat\n%s\nCOMMIT\n' "$(printf '%s\n' "${lines[@]}")" | iptables-restore --noflush; then
    nginx_warn "Не удалось вернуть правила NAT для порта 80. Верните их вручную:"
    for entry in "${PORT80_NAT_RULES[@]}"; do
      nginx_warn "  iptables -t nat -A PREROUTING ${entry#* }"
    done
    PORT80_NAT_RULES=()
    return 1
  fi
  PORT80_NAT_RULES=()
  nginx_publish_record nat
  nginx_log "Правила NAT для порта 80 возвращены"
}

# nginx_certbot_standalone <HTTP-порт ACME> <аргументы certbot> — остановить nginx и выполнить
# certbot без NAT порта 80. При прерывании (bash выполняет EXIT-trap и при SIGINT/SIGTERM)
# правила возвращаются, а остановленный здесь nginx запускается, иначе сервер остался бы без
# сайтов и перенаправления порта 80. Прежний EXIT-trap выполняется следом и восстанавливается.
# После certbot nginx запускает вызывающий код.
nginx_certbot_standalone() {
  local http_port="$1" prev_exit rc=0
  local -a prev=()
  shift
  prev_exit="$(trap -p EXIT)"
  [[ -z "$prev_exit" ]] || eval "prev=(${prev_exit})"
  NGINX_PREV_EXIT_TRAP="${prev[2]:-}"
  NGINX_STOPPED_FOR_ACME=false
  trap 'nginx_restore_port80_nat || true
    [[ "$NGINX_STOPPED_FOR_ACME" != true ]] || systemctl start nginx >/dev/null 2>&1 || true
    eval "$NGINX_PREV_EXIT_TRAP"' EXIT

  nginx_stop_for_standalone_acme "$http_port"
  nginx_temp_clear_port80_nat
  certbot "$@" || rc=$?
  nginx_restore_port80_nat || {
    [[ -z "${APAZ_PUBLISH_JOURNAL:-}" ]] || nginx_die "Не удалось вернуть правила NAT"
  }

  eval "${prev_exit:-trap - EXIT}"
  return "$rc"
}

# Запас до конца срока, при котором сертификат выпускается заново: рабочее автопродление до него не доводит.
NGINX_LE_MIN_LEFT_SECONDS=259200

# nginx_cert_valid_for <файл> <секунд> — сертификат читается и проживёт ещё столько.
nginx_cert_valid_for() {
  openssl x509 -in "$1" -noout -checkend "$2" >/dev/null 2>&1
}

# Способ продления, записанный certbot для домена: webroot, standalone, nginx, dns-*, manual; пусто — не certbot.
nginx_le_renewal_method() {
  local conf
  conf="$(nginx_letsencrypt_dir)/renewal/$1.conf"
  [[ -f "$conf" ]] || return 0
  sed -n 's/^authenticator[[:space:]]*=[[:space:]]*//p' "$conf" | tail -n 1
}

nginx_install_certbot_deploy_hook() {
  nginx_publish_record contents "$(nginx_letsencrypt_dir)/renewal-hooks/deploy/adminpanelaz.sh"
  bash "$ROOT_DIR/scripts/certbot-deploy-hook.sh" --install >&2 \
    || nginx_warn "Hook certbot не установлен: после продления сертификата перезагрузите nginx (или панель) вручную"
}

# nginx_le_align_renewal <домен> <webroot|standalone> — после смены способа публикации certbot продолжал бы
# продлевать прежним: standalone не займёт порт 80 при работающем nginx, webroot не ответит без него.
# certbot reconfigure сначала делает пробное продление и сохраняет новый способ, только если оно прошло.
# DNS и ручные способы от публикации не зависят — их не трогаем.
nginx_le_align_renewal() {
  local domain="$1" method="$2" current
  local -a args=(--standalone)
  current="$(nginx_le_renewal_method "$domain")"
  case "$current" in
    standalone | webroot) ;;
    nginx) [[ "$method" != webroot ]] || return 0 ;;
    *) return 0 ;;
  esac
  [[ "$current" != "$method" ]] || return 0
  [[ "$method" != webroot ]] || args=(--webroot -w "$(nginx_acme_webroot)")
  nginx_log "Сертификат ${domain}: способ продления ${current} → ${method} (пробное продление)…"
  if ! ADMINPANELAZ_CERT_ISSUE=1 certbot reconfigure --cert-name "$domain" --non-interactive "${args[@]}"; then
    nginx_warn "Способ продления сертификата ${domain} не изменён (${current}): автопродление может не сработать. Проверьте порт 80 и DNS, затем: certbot renew --cert-name ${domain} --dry-run"
  fi
}

nginx_obtain_letsencrypt_cert() {
  nginx_obtain_letsencrypt_cert_hosts "$2" "$1"
}

# Убрать сайт панели или портала. Файл называется по домену, и на том же домене может лежать чужой сайт.
nginx_remove_site() {
  local domain="$1"
  [ -n "$domain" ] || return 0
  nginx_conf_paths "$domain"
  if [[ -f "$NGINX_CONF_FILE" ]] && ! nginx_is_our_panel_vhost_file "$NGINX_CONF_FILE"; then
    nginx_warn "Сайт ${NGINX_CONF_FILE} создан не панелью — оставлен как есть"
    return 0
  fi
  nginx_install_txn_remember "$NGINX_CONF_FILE"
  nginx_install_txn_remember "$NGINX_ENABLED_LINK"
  rm -f "$NGINX_CONF_FILE"
  # Без файла сайта остаётся висячая ссылка, из-за которой nginx -t не проходит.
  if [[ -L "$NGINX_ENABLED_LINK" && ! -e "$NGINX_ENABLED_LINK" ]] || nginx_is_our_panel_vhost_file "$NGINX_ENABLED_LINK"; then
    rm -f "$NGINX_ENABLED_LINK"
  fi
}

# nginx_retire_site <домен> — снять панель или портал с домена целиком: свой сайт и include в чужом.
# Новый конфиг проверяется; если nginx -t не проходит именно из-за удаления, файлы возвращаются (код 1).
nginx_retire_site() {
  local domain="$1" was_ok=false
  [[ -n "$domain" ]] || return 0
  if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then
    was_ok=true
  fi
  nginx_cleanup_subpath_snippets_for_domain "$domain"
  nginx_remove_site "$domain"
  if [[ "$was_ok" == true ]] && ! nginx -t >/dev/null 2>&1; then
    nginx_install_txn_rollback
    nginx_warn "nginx -t не проходит после удаления сайта ${domain} — файлы возвращены, проверьте: sudo nginx -t"
    return 1
  fi
  nginx_install_txn_commit
  ! systemctl is-active --quiet nginx 2>/dev/null || systemctl reload nginx 2>/dev/null || true
}

# nginx_retire_previous_site <прежний домен> <новый домен> — после успешной публикации на новом домене.
nginx_retire_previous_site() {
  local old new
  old="$(nginx_normalize_host "$1")"
  new="$(nginx_normalize_host "$2")"
  [[ -n "$old" && "$old" != "$new" ]] || return 0
  if nginx_retire_site "$old"; then
    nginx_log "Прежний адрес ${old} снят с публикации"
  fi
}

# 0 = cert covers hostname (CN or SAN).
nginx_cert_covers_host() {
  local cert="$1"
  local host="$2"
  host="$(nginx_normalize_host "$host")"
  [[ -f "$cert" && -n "$host" ]] || return 1
  local text
  text="$(openssl x509 -in "$cert" -noout -text 2>/dev/null)" || return 1
  echo "$text" | grep -Eiq "DNS:${host}(,|$| )" && return 0
  echo "$text" | grep -Eiq "DNS:\\*\\.${host#*.}" && return 0
  local cn
  cn="$(openssl x509 -in "$cert" -noout -subject 2>/dev/null | sed -n 's/.*CN *= *\([^/,]*\).*/\1/p')"
  [[ "$(nginx_normalize_host "$cn")" == "$host" ]]
}

# Let's Encrypt for one or more -d names. First domain is the cert lineage directory name.
# Имён в SAN сертификата, по одному в строке.
nginx_cert_names() {
  openssl x509 -in "$1" -noout -ext subjectAltName 2>/dev/null | grep -oE 'DNS:[^,[:space:]]+' | cut -d: -f2 || true
}

# nginx_certbot_issue <email> <аргументы certbot> — webroot при работающем nginx, иначе standalone. Хосты — в NGINX_LE_HOSTS.
nginx_certbot_issue() {
  local email="$1" h http_acme_port ok=false rc=0
  local -a common=(certonly --non-interactive --agree-tos)
  shift
  if [[ -n "$email" ]]; then
    common+=(-m "$email")
  else
    common+=(--register-unsafely-without-email)
  fi
  common+=("$@")
  http_acme_port="${HTTP_ACME_PORT:-$(nginx_env_get HTTP_ACME_PORT)}"
  http_acme_port="${http_acme_port:-80}"
  mkdir -p "$(nginx_acme_webroot)/.well-known/acme-challenge"

  if systemctl is-active nginx >/dev/null 2>&1; then
    for h in "${NGINX_LE_HOSTS[@]}"; do
      nginx_install_temp_acme_http_vhost "$h" "$http_acme_port" || true
    done
    nginx_log "certbot webroot (nginx остаётся запущенным): ${NGINX_LE_HOSTS[*]}"
    ADMINPANELAZ_CERT_ISSUE=1 certbot "${common[@]}" --webroot -w "$(nginx_acme_webroot)" && ok=true
    for h in "${NGINX_LE_HOSTS[@]}"; do
      nginx_remove_temp_acme_http_vhost "$h"
    done
    [[ "$ok" != true ]] || return 0
    nginx_log "Webroot не сработал — certbot standalone (nginx будет остановлен)…"
  fi

  ADMINPANELAZ_CERT_ISSUE=1 nginx_certbot_standalone "$http_acme_port" "${common[@]}" --standalone || rc=$?
  systemctl start nginx 2>/dev/null || true
  return "$rc"
}

# Сертификат Let's Encrypt на один или несколько хостов; каталог сертификата называется по первому.
# Действующий сертификат не перевыпускается (лимиты Let's Encrypt), просроченный и почти просроченный — выпускается.
# NGINX_LE_EXACT_HOSTS=true — ровно эти имена: лишние из прежнего сертификата убираются.
nginx_obtain_letsencrypt_cert_hosts() {
  local email="$1" h primary cert_path reason="" name
  local -a NGINX_LE_HOSTS=() d_args=()
  shift
  for h in "$@"; do
    h="$(nginx_normalize_host "$h")"
    [[ -z "$h" ]] || NGINX_LE_HOSTS+=("$h")
  done
  [[ ${#NGINX_LE_HOSTS[@]} -ge 1 ]] || nginx_die "nginx_obtain_letsencrypt_cert_hosts: нет доменов"
  primary="${NGINX_LE_HOSTS[0]}"
  # Certbot добавляет версии в archive; для отката возвращаем указатели live и профиль продления.
  local le
  le="$(nginx_letsencrypt_dir)"
  nginx_publish_record file "$le/live/$primary/"{cert,chain,fullchain,privkey}.pem "$le/renewal/$primary.conf"
  cert_path="$(nginx_letsencrypt_dir)/live/${primary}/fullchain.pem"

  if [[ ! -f "$cert_path" ]]; then
    reason="сертификата ещё нет"
  elif ! nginx_cert_valid_for "$cert_path" "$NGINX_LE_MIN_LEFT_SECONDS"; then
    reason="срок действия истёк или истекает"
  else
    for h in "${NGINX_LE_HOSTS[@]}"; do
      nginx_cert_covers_host "$cert_path" "$h" || reason="в сертификате нет ${h}"
    done
  fi
  if [[ -f "$cert_path" ]]; then
    while IFS= read -r name; do
      if [[ "${NGINX_LE_EXACT_HOSTS:-false}" == true ]]; then
        [[ " ${NGINX_LE_HOSTS[*]} " == *" $name "* ]] || reason="в сертификате лишнее имя ${name}"
      # Прежние имена остаются: на них может работать другой сайт. Wildcard по HTTP не подтвердить.
      elif [[ "$name" != \** && " ${NGINX_LE_HOSTS[*]} " != *" $name "* ]]; then
        NGINX_LE_HOSTS+=("$name")
      fi
    done < <(nginx_cert_names "$cert_path")
  fi
  if [[ -z "$reason" ]]; then
    nginx_log "Сертификат Let's Encrypt для ${primary} действует, выпуск не нужен"
    nginx_install_certbot_deploy_hook
    return 0
  fi

  nginx_log "Let's Encrypt для ${primary}: ${reason}"
  nginx_ensure_certbot || nginx_die "Не удалось установить certbot"
  local rc=0
  case "$(nginx_le_renewal_method "$primary")" in
    "" | standalone | webroot | nginx)
      for h in "${NGINX_LE_HOSTS[@]}"; do
        d_args+=(-d "$h")
      done
      # --cert-name: перевыпуск в тот же каталог, а не в «<домен>-0001».
      # Подоболочка: занятый порт 80 — отказ в выпуске, а решение, продолжать ли с прежним сертификатом, ниже.
      (trap - EXIT; nginx_certbot_issue "$email" --cert-name "$primary" --renew-with-new-domains "${d_args[@]}") || rc=$?
      nginx_publish_record check
      ;;
    *)
      # Сертификат владельца сервера (DNS, вручную): продлеваем его же способом, список имён не меняем.
      if [[ "$reason" == "срок действия"* ]]; then
        ADMINPANELAZ_CERT_ISSUE=1 certbot renew --cert-name "$primary" --non-interactive || rc=$?
      else
        nginx_warn "Сертификат ${primary} выпущен способом $(nginx_le_renewal_method "$primary") — нужные имена добавьте в него сами"
        rc=1
      fi
      ;;
  esac

  if [[ "$rc" -eq 0 && -f "$cert_path" ]] && nginx_cert_valid_for "$cert_path" 0; then
    nginx_log "Сертификат Let's Encrypt получен: ${NGINX_LE_HOSTS[*]}"
    nginx_install_certbot_deploy_hook
    return 0
  fi
  if [[ "$reason" == "срок действия"* ]] && nginx_cert_valid_for "$cert_path" 0; then
    nginx_warn "Сертификат ${primary} скоро истекает, а продлить его не удалось — публикуем с прежним. Проверьте DNS и порт 80: certbot renew --dry-run"
    return 0
  fi
  if [[ "${NGINX_FAIL_SOFT:-false}" == true ]]; then
    nginx_warn "Не удалось получить сертификат Let's Encrypt для ${primary}"
    return 1
  fi
  nginx_die "Не удалось получить сертификат Let's Encrypt для ${NGINX_LE_HOSTS[*]}"
}

nginx_generate_selfsigned_hosts() {
  local cert_out="$1"
  local key_out="$2"
  nginx_publish_record contents "$cert_out" "$key_out"
  shift 2
  local -a hosts=("$@")
  [[ ${#hosts[@]} -ge 1 ]] || nginx_die "nginx_generate_selfsigned_hosts: нет имён"
  local primary="${hosts[0]}"
  mkdir -p "$(dirname "$cert_out")" "$(dirname "$key_out")"
  local san="" h
  for h in "${hosts[@]}"; do
    h="$(nginx_normalize_host "$h")"
    [[ -n "$h" ]] || continue
    if [[ -n "$san" ]]; then
      san="${san},DNS:${h}"
    else
      san="DNS:${h}"
    fi
  done
  local tmp
  tmp="$(mktemp)"
  cat >"$tmp" <<EOF
[req]
distinguished_name = req_distinguished_name
x509_extensions = v3_req
prompt = no
[req_distinguished_name]
CN = ${primary}
[v3_req]
subjectAltName = ${san}
EOF
  openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
    -keyout "$key_out" -out "$cert_out" \
    -config "$tmp" -extensions v3_req >/dev/null 2>&1 || {
    rm -f "$tmp"
    nginx_die "Не удалось создать самоподписанный сертификат"
  }
  rm -f "$tmp"
  nginx_log "Самоподписанный сертификат: ${hosts[*]} → ${cert_out}"
}

nginx_render_portal_template() {
  local portal_domain="$1"
  local backend_port="$2"
  local ssl_cert="$3"
  local ssl_key="$4"
  local https_port="${5:-443}"
  local http_port="${6:-80}"
  local template https_redirect_suffix portal_blocks rendered
  # Portal subdomain always serves at root (not panel ACCESS_PATH); allowlist only.
  template="$NGINX_TEMPLATE_DIR/adminpanelaz-portal.conf.template"
  nginx_check_render_inputs "$portal_domain" "$ssl_cert" "$ssl_key" || return 1
  nginx_ensure_cloudflare_realip_snippet
  nginx_ensure_cloudflare_origin_snippets
  https_redirect_suffix="$(nginx_https_redirect_suffix "$https_port")"
  portal_blocks="$(nginx_portal_location_blocks "$backend_port")"
  rendered="$(sed \
    -e "s|__DOMAIN__|${portal_domain}|g" \
    -e "s|__BACKEND_PORT__|${backend_port}|g" \
    -e "s|__HTTPS_PORT__|${https_port}|g" \
    -e "s|__HTTPS_REDIRECT_SUFFIX__|${https_redirect_suffix}|g" \
    -e "s|__HTTP_PORT__|${http_port}|g" \
    -e "s|__SSL_CERT__|${ssl_cert}|g" \
    -e "s|__SSL_KEY__|${ssl_key}|g" \
    "$template")" || { nginx_warn "Не удалось сформировать vhost портала"; return 1; }
  [[ -n "$rendered" ]] || { nginx_warn "Пустой vhost портала"; return 1; }
  PANEL_BLOCKS="$portal_blocks" RENDERED="$rendered" python3 - <<'PY'
import os
print(os.environ["RENDERED"].replace("__PANEL_LOCATION_BLOCKS__", os.environ["PANEL_BLOCKS"]), end="")
PY
}

nginx_install_portal_vhost() {
  local portal_domain="$1"
  local backend_port="$2"
  local ssl_cert="$3"
  local ssl_key="$4"
  local https_port="${5:-443}"
  local http_port="${6:-80}"
  local conf
  conf="$(nginx_render_portal_template "$portal_domain" "$backend_port" "$ssl_cert" "$ssl_key" "$https_port" "$http_port")" \
    || return 1
  nginx_install_site "$conf" "$portal_domain" "true"
}

# Main entry: provision portal host for current PUBLISH_MODE.
# Env: PORTAL_DOMAIN (required), DOMAIN, EMAIL, BACKEND_PORT, HTTPS_PUBLIC_PORT, HTTP_ACME_PORT, SSL_CERT, SSL_KEY
nginx_provision_portal_domain() {
  local portal_domain
  portal_domain="$(nginx_normalize_host "${1:-${PORTAL_DOMAIN:-}}")"
  [[ -n "$portal_domain" ]] || nginx_die "PORTAL_DOMAIN не задан"

  local panel_domain
  panel_domain="$(nginx_normalize_host "$(nginx_env_get DOMAIN)")"
  [[ -z "$panel_domain" ]] && panel_domain="$(nginx_normalize_host "${DOMAIN:-}")"
  local old_portal
  old_portal="$(nginx_normalize_host "$(nginx_env_get PORTAL_DOMAIN)")"

  if [[ -n "$panel_domain" && "$portal_domain" == "$panel_domain" ]]; then
    nginx_die "Хост портала не должен совпадать с доменом панели (${panel_domain})"
  fi
  nginx_assert_domain_not_az_vpn_host "$portal_domain"

  local mode
  mode="${PUBLISH_MODE:-}"
  if [[ -z "$mode" ]]; then
    mode="$(nginx_env_get PUBLISH_MODE)"
  fi
  mode="${mode:-}"
  local backend_port https_port http_port email
  backend_port="${BACKEND_PORT:-$(nginx_env_get BACKEND_PORT)}"
  backend_port="${backend_port:-8000}"
  https_port="${HTTPS_PUBLIC_PORT:-$(nginx_env_get HTTPS_PUBLIC_PORT)}"
  https_port="${https_port:-443}"
  http_port="${HTTP_ACME_PORT:-$(nginx_env_get HTTP_ACME_PORT)}"
  http_port="${http_port:-80}"
  email="${EMAIL:-}"

  local ssl_cert ssl_key
  ssl_cert="${SSL_CERT:-$(nginx_env_get SSL_CERT)}"
  ssl_key="${SSL_KEY:-$(nginx_env_get SSL_KEY)}"

  case "$mode" in
    nginx_le)
      nginx_ensure_nginx || nginx_die "Не удалось установить nginx"
      nginx_obtain_letsencrypt_cert_hosts "$email" "$portal_domain"
      ssl_cert="$(nginx_letsencrypt_dir)/live/${portal_domain}/fullchain.pem"
      ssl_key="$(nginx_letsencrypt_dir)/live/${portal_domain}/privkey.pem"
      nginx_install_portal_vhost "$portal_domain" "$backend_port" "$ssl_cert" "$ssl_key" "$https_port" "$http_port"
      nginx_le_align_renewal "$portal_domain" webroot
      ;;
    nginx_selfsigned)
      nginx_ensure_nginx || nginx_die "Не удалось установить nginx"
      if [[ -n "$panel_domain" ]]; then
        nginx_generate_selfsigned_hosts "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY" "$panel_domain" "$portal_domain"
      else
        nginx_generate_selfsigned_hosts "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY" "$portal_domain"
      fi
      nginx_install_portal_vhost "$portal_domain" "$backend_port" \
        "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY" "$https_port" "$http_port"
      ;;
    nginx_custom)
      nginx_ensure_nginx || nginx_die "Не удалось установить nginx"
      if [[ -z "$ssl_cert" || -z "$ssl_key" ]] && [[ -n "$panel_domain" ]] \
        && nginx_resolve_panel_ssl_cert_paths "$panel_domain"; then
        ssl_cert="$NGINX_SSL_CERT"
        ssl_key="$NGINX_SSL_KEY"
      fi
      [[ -n "$ssl_cert" && -n "$ssl_key" ]] || nginx_die "Для nginx_custom нужны SSL_CERT и SSL_KEY"
      [[ -f "$ssl_cert" && -f "$ssl_key" ]] || nginx_die "Файлы сертификата не найдены: $ssl_cert / $ssl_key"
      if ! nginx_cert_covers_host "$ssl_cert" "$portal_domain"; then
        nginx_die "Сертификат не покрывает хост портала ${portal_domain}. Добавьте SAN или укажите другой cert."
      fi
      nginx_install_portal_vhost "$portal_domain" "$backend_port" "$ssl_cert" "$ssl_key" "$https_port" "$http_port"
      ;;
    uvicorn_le)
      [[ -n "$panel_domain" ]] || nginx_die "DOMAIN панели обязателен для uvicorn_le + портал"
      nginx_obtain_letsencrypt_cert_hosts "$email" "$panel_domain" "$portal_domain"
      ssl_cert="$(nginx_letsencrypt_dir)/live/${panel_domain}/fullchain.pem"
      ssl_key="$(nginx_letsencrypt_dir)/live/${panel_domain}/privkey.pem"
      nginx_env_set SSL_CERT "$ssl_cert"
      nginx_env_set SSL_KEY "$ssl_key"
      nginx_log "SAN-сертификат обновлён для uvicorn; перезапустите панель"
      ;;
    uvicorn_selfsigned)
      local names=()
      [[ -n "$panel_domain" ]] && names+=("$panel_domain")
      names+=("$portal_domain")
      nginx_generate_selfsigned_hosts "$NGINX_SELF_SIGNED_CERT" "$NGINX_SELF_SIGNED_KEY" "${names[@]}"
      nginx_env_set SSL_CERT "$NGINX_SELF_SIGNED_CERT"
      nginx_env_set SSL_KEY "$NGINX_SELF_SIGNED_KEY"
      ;;
    uvicorn_custom)
      [[ -n "$ssl_cert" && -n "$ssl_key" ]] || nginx_die "Для uvicorn_custom нужны SSL_CERT и SSL_KEY"
      [[ -f "$ssl_cert" && -f "$ssl_key" ]] || nginx_die "Файлы сертификата не найдены"
      if ! nginx_cert_covers_host "$ssl_cert" "$portal_domain"; then
        nginx_die "Сертификат не покрывает хост портала ${portal_domain}. Добавьте SAN."
      fi
      ;;
    http_direct|"")
      if [[ -z "$mode" || "$mode" == "http_direct" ]]; then
        nginx_warn "Режим http_direct: TLS не настраивается. Портал: http://${portal_domain}:${backend_port}/p/…"
      else
        nginx_die "Неизвестный PUBLISH_MODE=${mode}"
      fi
      ;;
    *)
      nginx_die "Неподдерживаемый PUBLISH_MODE для портала: ${mode:-<пусто>}"
      ;;
  esac

  nginx_env_set PORTAL_DOMAIN "$portal_domain"
  if [[ -n "$old_portal" && "$old_portal" != "$panel_domain" ]]; then
    nginx_retire_previous_site "$old_portal" "$portal_domain"
  fi
  local access_url
  if [[ "$mode" == "http_direct" || -z "$mode" ]]; then
    access_url="http://${portal_domain}:${backend_port}/"
  elif [[ "$mode" == uvicorn_le || "$mode" == uvicorn_selfsigned || "$mode" == uvicorn_custom ]]; then
    access_url="https://${portal_domain}:${backend_port}/"
  elif [[ "$https_port" != "443" ]]; then
    access_url="https://${portal_domain}:${https_port}/"
  else
    access_url="https://${portal_domain}/"
  fi
  echo "PORTAL_ACCESS_URL=${access_url}"
  nginx_log "Портал настроен: ${portal_domain} (режим ${mode:-http_direct})"
}

# nginx_remove_portal — снять клиентский портал: сайт, сертификат, PORTAL_DOMAIN. Код 1 — снято не всё.
nginx_remove_portal() {
  local portal="$1" panel mode cert conf name rc=0 in_use=false
  local -a names=()
  panel="$(nginx_normalize_host "$(nginx_env_get DOMAIN)")"
  mode="$(nginx_env_get PUBLISH_MODE)"
  [[ "$portal" != "$panel" ]] || nginx_die "${portal} — домен панели, а не портала"

  nginx_conf_paths "$portal"
  conf="$NGINX_CONF_FILE"
  if [[ -f "$conf" ]]; then
    nginx_retire_site "$portal" || return 1
    [[ ! -f "$conf" ]] || return 1
    nginx_log "Сайт портала снят: ${portal}"
  else
    nginx_log "Сайта портала ${portal} в nginx нет"
  fi

  cert="$(nginx_letsencrypt_dir)/live/${portal}"
  if [[ -n "$(nginx_le_renewal_method "$portal")" ]]; then
    ! grep -RqsF -- "$cert/" "$(nginx_sites_enabled_dir)" "$(nginx_conf_d_dir)" || in_use=true
    if [[ "$in_use" == true || "$(nginx_cert_names "$cert/fullchain.pem")" != "$portal" ]]; then
      nginx_warn "Сертификат ${portal} используется не только порталом — оставлен"
    elif certbot delete --cert-name "$portal" --non-interactive; then
      nginx_log "Сертификат ${portal} удалён"
    else
      nginx_warn "Сертификат ${portal} не удалён: certbot delete --cert-name ${portal}"
      rc=1
    fi
  fi
  # Общий сертификат панели: когда DNS портала исчезнет, certbot не продлит его целиком, вместе с именем панели.
  cert="$(nginx_letsencrypt_dir)/live/${panel}/fullchain.pem"
  if [[ "$mode" == uvicorn_le && -n "$panel" ]] && nginx_cert_names "$cert" | grep -Fxq -- "$portal"; then
    names=("$panel")
    while IFS= read -r name; do
      [[ "$name" == "$panel" || "$name" == "$portal" ]] || names+=("$name")
    done < <(nginx_cert_names "$cert")
    if (trap - EXIT; NGINX_LE_EXACT_HOSTS=true nginx_obtain_letsencrypt_cert_hosts "" "${names[@]}"); then
      nginx_log "Сертификат панели выпущен без имени портала; примените: systemctl restart ${SERVICE_NAME:-adminpanelaz}"
    else
      nginx_warn "Имя ${portal} осталось в сертификате панели: пока его DNS не ведёт сюда, автопродление не пройдёт"
      rc=1
    fi
  fi
  nginx_env_unset PORTAL_DOMAIN
  return "$rc"
}
