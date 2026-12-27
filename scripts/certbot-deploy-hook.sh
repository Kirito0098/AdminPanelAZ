#!/usr/bin/env bash
# Подхват продлённого сертификата Let's Encrypt. certbot продлевает файлы сам, но nginx и панель держат
# прежний сертификат в памяти: без этого hook сайт отдаёт просроченный, пока их кто-нибудь не перезапустит.
#
#   certbot-deploy-hook.sh             выполнить (certbot передаёт RENEWED_LINEAGE)
#   certbot-deploy-hook.sh --install   поставить в renewal-hooks/deploy (публикация, установка, обновление)
#   certbot-deploy-hook.sh --remove    убрать (удаление панели)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/backend/.env}"
SERVICE_NAME="${SERVICE_NAME:-adminpanelaz}"
LETSENCRYPT_DIR="${LETSENCRYPT_DIR:-/etc/letsencrypt}"
SITES_ENABLED_DIR="${NGINX_SITES_ENABLED_DIR:-/etc/nginx/sites-enabled}"
CONF_D_DIR="${NGINX_CONF_D_DIR:-/etc/nginx/conf.d}"
HOOK_FILE="$LETSENCRYPT_DIR/renewal-hooks/deploy/adminpanelaz.sh"

# shellcheck source=scripts/env-file.sh
source "$ROOT_DIR/scripts/env-file.sh"

# В каталоге certbot лежит только ссылка на этот файл: логика обновляется вместе с кодом панели.
hook_wrapper() {
  local script
  printf -v script '%q' "$ROOT_DIR/scripts/certbot-deploy-hook.sh"
  printf '#!/usr/bin/env bash\n# AdminPanelAZ: подхват продлённого сертификата, ставится установщиком панели.\n'
  printf '[[ -f %s ]] || exit 0\nexec bash %s\n' "$script" "$script"
}

hook_install() {
  local wanted
  [[ -d "$LETSENCRYPT_DIR" ]] || return 0
  wanted="$(hook_wrapper)"
  if [[ -x "$HOOK_FILE" && "$(cat "$HOOK_FILE")" == "$wanted" ]]; then
    return 0
  fi
  mkdir -p "$(dirname "$HOOK_FILE")"
  printf '%s\n' "$wanted" >"$HOOK_FILE"
  chmod 755 "$HOOK_FILE"
  echo "[certbot-hook] Установлен: $HOOK_FILE"
}

# Сертификат стоит в каком-либо включённом сайте nginx (панель, портал, чужой сайт с панелью в подпути).
nginx_uses_lineage() {
  grep -RqsF -- "$1/" "$SITES_ENABLED_DIR" "$CONF_D_DIR"
}

hook_run() {
  local lineage="${RENEWED_LINEAGE:-}" rc=0
  # Выпуск из скриптов публикации: nginx и панель перезапускают они сами, после смены настроек.
  [[ "${ADMINPANELAZ_CERT_ISSUE:-}" != 1 ]] || return 0
  [[ -n "$lineage" ]] || return 0

  if nginx_uses_lineage "$lineage" && systemctl is-active --quiet nginx; then
    if nginx -t >/dev/null 2>&1; then
      systemctl reload nginx || rc=1
    else
      echo "[certbot-hook] nginx -t не проходит — nginx не перезагружен, прежний сертификат остался в памяти" >&2
      rc=1
    fi
  fi
  # HTTPS на самой панели: uvicorn читает сертификат только при запуске.
  if env_file_bool "$ENV_FILE" USE_HTTPS && [[ "$(env_file_get "$ENV_FILE" SSL_CERT)" == "$lineage/"* ]]; then
    systemctl try-restart "$SERVICE_NAME" || rc=1
  fi
  return "$rc"
}

case "${1:-}" in
  "") hook_run ;;
  --install) hook_install ;;
  --remove) rm -f -- "$HOOK_FILE" ;;
  *)
    echo "Использование: $0 [--install|--remove]" >&2
    exit 2
    ;;
esac
