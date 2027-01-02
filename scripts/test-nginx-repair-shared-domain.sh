#!/usr/bin/env bash
# «Починить nginx» и тумблер Cloudflare не должны сносить чужой vhost того же домена: панель
# публикуется подпутём (ACCESS_PATH) на общем домене. Чужие vhost'ы удаляются только явным
# --drop-foreign-vhosts.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export ENV_FILE="$TMP/.env"
export SYSTEMD_UNIT_DIR="$TMP/units"
mkdir -p "$SYSTEMD_UNIT_DIR" "$TMP/state/publication"
printf 'Environment=ADMINPANELAZ_STATE_DIR=%s/state\n' "$TMP" >"$SYSTEMD_UNIT_DIR/adminpanelaz.service"
unset ADMINPANELAZ_STATE_DIR
export NGINX_SITES_AVAILABLE_DIR="$TMP/nginx/sites-available"
export NGINX_SITES_ENABLED_DIR="$TMP/nginx/sites-enabled"
export NGINX_CONF_D_DIR="$TMP/nginx/conf.d"
export NGINX_SNIPPETS_DIR="$TMP/nginx/snippets"
export NGINX_BACKUPS_DIR="$TMP/nginx/backups"
export NGINX_DEFAULT_DENY=0
export CALLS_LOG="$TMP/calls.log"
DOMAIN="panel.example.com"
FOREIGN="site"
SNIPPET="adminpanelaz-panel_example_com-panel.conf"

mkdir -p "$TMP/bin"
cat >"$TMP/bin/id" <<'EOF'
#!/usr/bin/env bash
[[ "${1:-}" == -u ]] && { echo 0; exit 0; }
exec /usr/bin/id "$@"
EOF
cat >"$TMP/bin/nginx" <<'EOF'
#!/usr/bin/env bash
case "${1:-}" in
  -t) exit 0 ;;
  -T) exit 0 ;;
  -v) echo "nginx version: nginx/1.24.0" >&2; exit 0 ;;
esac
exit 0
EOF
cat >"$TMP/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
echo "$*" >>"${CALLS_LOG:?}"
exit 0
EOF
cat >"$TMP/bin/curl" <<'EOF'
#!/usr/bin/env bash
printf '%s' "${CURL_CODE:-200}"
exit 0
EOF
chmod +x "$TMP/bin/"*
export PATH="$TMP/bin:$PATH"

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

seed() {
  local access_path="$1"
  rm -rf "$TMP/nginx" "$TMP/certs"
  mkdir -p "$NGINX_SITES_AVAILABLE_DIR" "$NGINX_SITES_ENABLED_DIR" "$NGINX_CONF_D_DIR" \
    "$NGINX_SNIPPETS_DIR" "$NGINX_BACKUPS_DIR" "$TMP/certs"
  printf -- '-----BEGIN CERTIFICATE-----\n' >"$TMP/certs/panel.crt"
  printf -- '-----BEGIN PRIVATE KEY-----\n' >"$TMP/certs/panel.key"
  {
    printf 'DOMAIN=%s\n' "$DOMAIN"
    printf 'PUBLISH_MODE=nginx_le\nBACKEND_PORT=8000\nBEHIND_NGINX=true\n'
    printf 'HTTPS_PUBLIC_PORT=443\nHTTP_ACME_PORT=80\n'
    printf 'SSL_CERT=%s\nSSL_KEY=%s\n' "$TMP/certs/panel.crt" "$TMP/certs/panel.key"
    [[ -z "$access_path" ]] || printf 'ACCESS_PATH=%s\n' "$access_path"
  } >"$ENV_FILE"
  printf '# чужой сайт\nserver {\n    listen 443 ssl;\n    server_name %s;\n    root /srv/site;\n}\n' \
    "$DOMAIN" >"$NGINX_SITES_AVAILABLE_DIR/$FOREIGN"
  ln -s "../sites-available/$FOREIGN" "$NGINX_SITES_ENABLED_DIR/$FOREIGN"
  : >"$CALLS_LOG"
}

run_repair() {
  local rc=0
  bash "$ROOT_DIR/scripts/nginx-repair.sh" --non-interactive "$@" >"$TMP/out" 2>&1 || rc=$?
  printf '%s' "$rc"
}

echo "[test] прямой ремонт не меняет сайт и службы в ожидании подтверждения публикации"
seed /panel
cp "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN" "$TMP/original"
touch "$TMP/state/publication/pending.json"
rc="$(run_repair --drop-foreign-vhosts)"
[[ "$rc" -ne 0 && ! -s "$CALLS_LOG" ]] && cmp -s "$TMP/original" "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN" \
  && ok "при публикации ремонт не начался" || bad "ремонт вмешался в публикацию"
rm "$TMP/state/publication/pending.json"

echo "[test] подпуть на общем домене: чужой vhost остаётся, snippet панели встроен"
seed /panel
rc="$(run_repair)"
[[ "$rc" -eq 0 ]] && ok "repair прошёл" || bad "код $rc: $(tail -3 "$TMP/out")"
[[ -f "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN" ]] && ok "чужой vhost на месте" || bad "чужой vhost удалён"
grep -qF "include snippets/${SNIPPET};" "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN" \
  && ok "include snippet панели в чужом vhost" || bad "нет include в чужом vhost"
[[ -f "$NGINX_SNIPPETS_DIR/$SNIPPET" ]] && ok "snippet панели создан" || bad "snippet панели не создан"
[[ ! -e "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" ]] \
  && ok "выделенный vhost панели не создан" || bad "создан выделенный vhost на весь домен"
[[ -L "$NGINX_SITES_ENABLED_DIR/$FOREIGN" ]] && ok "симлинк чужого сайта цел" || bad "симлинк чужого сайта сломан"
grep -q "reload nginx" "$CALLS_LOG" && ok "nginx перезагружен" || bad "nginx не перезагружен"

echo "[test] тот же сценарий с --drop-foreign-vhosts: чужой vhost удалён в backups, стоит выделенный"
seed /panel
rc="$(run_repair --drop-foreign-vhosts)"
[[ "$rc" -eq 0 ]] && ok "repair прошёл" || bad "код $rc: $(tail -3 "$TMP/out")"
[[ ! -e "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN" ]] && ok "чужой vhost удалён" || bad "чужой vhost остался"
[[ -f "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" ]] && ok "выделенный vhost установлен" \
  || bad "выделенный vhost не установлен"
grep -rqF 'чужой сайт' "$NGINX_BACKUPS_DIR" && ok "чужой vhost сохранён в backups" || bad "бэкапа чужого vhost нет"

echo "[test] корень домена без ACCESS_PATH: чужой vhost домена заменяется выделенным (прежнее поведение)"
seed ""
rc="$(run_repair)"
[[ "$rc" -eq 0 ]] && ok "repair прошёл" || bad "код $rc: $(tail -3 "$TMP/out")"
[[ ! -e "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN" ]] && ok "чужой vhost домена убран" || bad "чужой vhost остался"
[[ -f "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" ]] && ok "выделенный vhost установлен" \
  || bad "выделенный vhost не установлен"

echo "[test] подпуть без чужого vhost: выделенный vhost панели переустанавливается"
seed /panel
rm -f "$NGINX_SITES_ENABLED_DIR/$FOREIGN" "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN"
rc="$(run_repair)"
[[ "$rc" -eq 0 ]] && ok "repair прошёл" || bad "код $rc: $(tail -3 "$TMP/out")"
[[ -f "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" ]] && ok "выделенный vhost установлен" \
  || bad "выделенный vhost не установлен"
grep -qF 'location ^~ /panel/' "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" \
  && ok "vhost учитывает ACCESS_PATH" || bad "vhost не учитывает ACCESS_PATH"

echo "[test] nginx_custom: путь к сертификату есть только в сайте панели — восстановление его сохраняет"
seed ""
rm -f "$NGINX_SITES_ENABLED_DIR/$FOREIGN" "$NGINX_SITES_AVAILABLE_DIR/$FOREIGN"
sed -i '/^SSL_/d; s/^PUBLISH_MODE=.*/PUBLISH_MODE=nginx_custom/' "$ENV_FILE"
printf '# AdminPanelAZ — vhost\nserver {\n    listen 443 ssl;\n    server_name %s;\n    ssl_certificate %s;\n    ssl_certificate_key %s;\n}\n' \
  "$DOMAIN" "$TMP/certs/panel.crt" "$TMP/certs/panel.key" >"$NGINX_SITES_AVAILABLE_DIR/panel_example_com"
ln -s ../sites-available/panel_example_com "$NGINX_SITES_ENABLED_DIR/panel_example_com"
for n in 1 2; do
  rc="$(run_repair)"
  [[ "$rc" -eq 0 ]] && grep -qF "ssl_certificate $TMP/certs/panel.crt;" "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" \
    && ok "запуск $n: сертификат прежний" || bad "запуск $n, код $rc: $(tail -3 "$TMP/out")"
done

if [[ ! -f /etc/ssl/certs/adminpanelaz.crt ]]; then
  echo "[test] сертификата нет нигде: отказ до удаления сайтов"
  rm -f "$TMP/certs/panel.crt"
  before="$(cat "$NGINX_SITES_AVAILABLE_DIR/panel_example_com")"
  rc="$(run_repair)"
  [[ "$rc" -ne 0 && "$(cat "$NGINX_SITES_AVAILABLE_DIR/panel_example_com")" == "$before" \
    && -L "$NGINX_SITES_ENABLED_DIR/panel_example_com" ]] && ok "сайт панели на месте" || bad "код $rc, сайт изменён"
fi

echo
echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
