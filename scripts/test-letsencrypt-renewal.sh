#!/usr/bin/env bash
# Жизнь сертификата Let's Encrypt после выпуска: продлённый подхватывают nginx и панель, просроченный
# перевыпускается, способ продления следует за способом публикации, снятый портал не ломает продление панели.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export ENV_FILE="$TMP/.env" CALLS="$TMP/calls" LETSENCRYPT_DIR="$TMP/le"
export NGINX_SITES_AVAILABLE_DIR="$TMP/nginx/sites-available" NGINX_SITES_ENABLED_DIR="$TMP/nginx/sites-enabled"
export NGINX_CONF_D_DIR="$TMP/nginx/conf.d" NGINX_SNIPPETS_DIR="$TMP/nginx/snippets"
export NGINX_BACKUPS_DIR="$TMP/nginx/backups" NGINX_ACME_WEBROOT="$TMP/www"
mkdir -p "$NGINX_SITES_AVAILABLE_DIR" "$NGINX_SITES_ENABLED_DIR" "$NGINX_CONF_D_DIR" "$NGINX_SNIPPETS_DIR" \
  "$NGINX_BACKUPS_DIR" "$TMP/bin" "$LETSENCRYPT_DIR/live" "$LETSENCRYPT_DIR/renewal"

# make_cert <каталог live> <дней> <имя…>
make_cert() {
  local name="$1" days="$2" san="" h
  shift 2
  for h in "$@"; do san+="${san:+,}DNS:$h"; done
  mkdir -p "$LETSENCRYPT_DIR/live/$name"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days "$days" -subj "/CN=$1" \
    -addext "subjectAltName=$san" -keyout "$LETSENCRYPT_DIR/live/$name/privkey.pem" \
    -out "$LETSENCRYPT_DIR/live/$name/fullchain.pem" 2>/dev/null
}
export -f make_cert

cat >"$TMP/bin/certbot" <<'SH'
#!/usr/bin/env bash
echo "certbot issue=${ADMINPANELAZ_CERT_ISSUE:-} $*" >>"$CALLS"
[[ "${CERTBOT_FAIL:-}" != 1 ]] || exit 1
[[ "$1" == certonly ]] || exit 0
names=() name=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -d) names+=("$2"); shift ;;
    --cert-name) name="$2"; shift ;;
  esac
  shift
done
make_cert "$name" 90 "${names[@]}"
SH
printf '#!/usr/bin/env bash\necho "systemctl $*" >>"$CALLS"\n' >"$TMP/bin/systemctl"
# shellcheck disable=SC2016
printf '#!/usr/bin/env bash\n[[ "$1" != -t || "${NGINX_T_FAIL:-}" != 1 ]]\n' >"$TMP/bin/nginx"
chmod +x "$TMP/bin/"*
export PATH="$TMP/bin:$PATH"

# shellcheck source=scripts/nginx-common.sh
source "$ROOT_DIR/scripts/nginx-common.sh"
nginx_common_init
nginx_ensure_certbot() { :; }
nginx_install_temp_acme_http_vhost() { :; }
nginx_remove_temp_acme_http_vhost() { :; }
# Порт 80 и правила NAT сервера, где идёт тест, к делу не относятся.
nginx_stop_for_standalone_acme() { :; }
nginx_temp_clear_port80_nat() { :; }

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }
check() { if eval "$1"; then ok "$2"; else bad "$2: $(tr '\n' ';' <"$CALLS")"; fi; }
HOOK="$LETSENCRYPT_DIR/renewal-hooks/deploy/adminpanelaz.sh"
P=panel.example.com
# trap - EXIT: иначе подоболочка выполнит уборку всего теста.
obtain() { : >"$CALLS"; rc=0; (trap - EXIT; nginx_obtain_letsencrypt_cert "$P" "") >"$TMP/out" 2>&1 || rc=$?; }

echo "[test] выпуск: действующий сертификат не перевыпускается, просроченный — в тот же каталог со всеми именами"
printf 'DOMAIN=%s\n' "$P" >"$ENV_FILE"
make_cert "$P" 60 "$P"
obtain
check '[[ "$rc" == 0 ]] && ! grep -q certbot "$CALLS"' "действующий не тронут"
check '[[ -x "$HOOK" ]]' "hook поставлен и для уже выпущенного сертификата"
make_cert "$P" 1 "$P" "www.example.com"
printf 'authenticator = webroot\n' >"$LETSENCRYPT_DIR/renewal/$P.conf"
obtain
check '[[ "$rc" == 0 ]] && grep -q "certonly.*--cert-name $P .*-d $P -d www.example.com" "$CALLS"' "истекающий перевыпущен"
check 'grep -q "issue=1" "$CALLS"' "при выпуске hook панель не перезапускает"
make_cert "$P" 1 "$P"
CERTBOT_FAIL=1 obtain
check '[[ "$rc" == 0 ]]' "ещё живой сертификат: сбой продления не рушит публикацию"
make_cert "$P" 1 "$P"
printf 'authenticator = dns-cloudflare\n' >"$LETSENCRYPT_DIR/renewal/$P.conf"
obtain
check 'grep -q "renew --cert-name $P" "$CALLS" && ! grep -q certonly "$CALLS"' "DNS-сертификат продлевается своим способом"

echo "[test] способ продления меняется вслед за публикацией"
printf 'authenticator = standalone\n' >"$LETSENCRYPT_DIR/renewal/$P.conf"
: >"$CALLS"; nginx_le_align_renewal "$P" webroot 2>/dev/null
check 'grep -q "reconfigure --cert-name $P .*--webroot -w $NGINX_ACME_WEBROOT" "$CALLS"' "standalone → webroot"
printf 'authenticator = webroot\n' >"$LETSENCRYPT_DIR/renewal/$P.conf"
: >"$CALLS"; nginx_le_align_renewal "$P" webroot
check '[[ ! -s "$CALLS" ]]' "совпадающий способ не трогаем"

echo "[test] hook после продления"
run_hook() { : >"$CALLS"; rc=0; env "$@" bash "$HOOK" >"$TMP/out" 2>&1 || rc=$?; }
lineage="$LETSENCRYPT_DIR/live/$P"
printf '# AdminPanelAZ — vhost\nserver { ssl_certificate %s/fullchain.pem; }\n' "$lineage" >"$NGINX_SITES_AVAILABLE_DIR/panel_example_com"
ln -s "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" "$NGINX_SITES_ENABLED_DIR/panel_example_com"
printf 'DOMAIN=%s\nPUBLISH_MODE=nginx_le\n' "$P" >"$ENV_FILE"
run_hook RENEWED_LINEAGE="$lineage"
check '[[ "$rc" == 0 ]] && grep -q "systemctl reload nginx" "$CALLS" && ! grep -q adminpanelaz "$CALLS"' "nginx перезагружен, панель нет"
run_hook RENEWED_LINEAGE="$lineage" NGINX_T_FAIL=1
check '[[ "$rc" != 0 ]] && ! grep -q reload "$CALLS"' "сломанный конфиг не применяется"
run_hook RENEWED_LINEAGE="$LETSENCRYPT_DIR/live/other.example"
check '[[ "$rc" == 0 ]] && ! grep -q "reload\|restart" "$CALLS"' "чужой сертификат не наш"
run_hook RENEWED_LINEAGE="$lineage" ADMINPANELAZ_CERT_ISSUE=1
check '[[ ! -s "$CALLS" ]]' "во время публикации hook молчит"
rm -f "$NGINX_SITES_ENABLED_DIR/panel_example_com"
printf 'PUBLISH_MODE=uvicorn_le\nUSE_HTTPS=true\nSSL_CERT=%s/fullchain.pem\n' "$lineage" >"$ENV_FILE"
run_hook RENEWED_LINEAGE="$lineage"
check 'grep -q "systemctl try-restart adminpanelaz" "$CALLS"' "HTTPS на uvicorn: панель перезапущена"
bash "$ROOT_DIR/scripts/certbot-deploy-hook.sh" --remove
check '[[ ! -e "$HOOK" ]]' "hook удаляется"

echo "[test] снятие портала"
PORTAL=portal.example.com
portal_site() {
  printf '%s\nserver { listen 443 ssl; server_name %s; ssl_certificate %s/live/%s/fullchain.pem; }\n' \
    "${1:-# AdminPanelAZ — Client portal}" "$PORTAL" "$LETSENCRYPT_DIR" "$PORTAL" >"$NGINX_SITES_AVAILABLE_DIR/portal_example_com"
  ln -sf "$NGINX_SITES_AVAILABLE_DIR/portal_example_com" "$NGINX_SITES_ENABLED_DIR/portal_example_com"
}
remove_portal() { : >"$CALLS"; rc=0; bash "$ROOT_DIR/scripts/nginx-setup-portal.sh" --remove >"$TMP/out" 2>&1 || rc=$?; }
make_cert "$PORTAL" 60 "$PORTAL"
printf 'authenticator = webroot\n' >"$LETSENCRYPT_DIR/renewal/$PORTAL.conf"
printf 'DOMAIN=%s\nPUBLISH_MODE=nginx_le\nPORTAL_DOMAIN=%s\n' "$P" "$PORTAL" >"$ENV_FILE"
portal_site
if [[ "$(id -u)" -eq 0 ]]; then
  remove_portal
  check '[[ "$rc" == 0 && ! -e "$NGINX_SITES_AVAILABLE_DIR/portal_example_com" && ! -L "$NGINX_SITES_ENABLED_DIR/portal_example_com" ]]' "сайт снят"
  check 'grep -q "certbot .*delete --cert-name $PORTAL" "$CALLS"' "сертификат портала удалён"
  check '! grep -q PORTAL_DOMAIN "$ENV_FILE"' "PORTAL_DOMAIN убран"
  printf 'PORTAL_DOMAIN=%s\n' "$PORTAL" >>"$ENV_FILE"
  portal_site "# чужой сайт"
  remove_portal
  check '[[ "$rc" != 0 && -f "$NGINX_SITES_AVAILABLE_DIR/portal_example_com" ]]' "чужой сайт остаётся, код ошибки честный"
  rm -f "$NGINX_SITES_AVAILABLE_DIR/portal_example_com" "$NGINX_SITES_ENABLED_DIR/portal_example_com" "$LETSENCRYPT_DIR/renewal/$PORTAL.conf"
  make_cert "$P" 60 "$P" "$PORTAL"
  printf 'DOMAIN=%s\nPUBLISH_MODE=uvicorn_le\nPORTAL_DOMAIN=%s\n' "$P" "$PORTAL" >"$ENV_FILE"
  printf 'authenticator = webroot\n' >"$LETSENCRYPT_DIR/renewal/$P.conf"
  ENV_FILE="$ENV_FILE" remove_portal
  check 'grep -q "certonly .*-d $P" "$CALLS" && ! grep -q -- "-d $PORTAL" "$CALLS"' "сертификат панели выпущен без портала"
fi

echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
