#!/usr/bin/env bash
# Переход с nginx на «HTTP без nginx»: домен нужен до очистки .env (nginx_apply_direct_http_env
# удаляет DOMAIN), иначе vhost панели остаётся живым при PUBLISH_MODE=http_direct.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

export ENV_FILE="$TMP/.env"
export NGINX_SITES_AVAILABLE_DIR="$TMP/nginx/sites-available"
export NGINX_SITES_ENABLED_DIR="$TMP/nginx/sites-enabled"
export NGINX_CONF_D_DIR="$TMP/nginx/conf.d"
export NGINX_SNIPPETS_DIR="$TMP/nginx/snippets"
export NGINX_BACKUPS_DIR="$TMP/nginx/backups"
export NGINX_SKIP_FIREWALL=true
export CALLS_LOG="$TMP/calls.log"
DOMAIN="panel.example.com"

mkdir -p "$TMP/bin"
cat >"$TMP/bin/id" <<'EOF'
#!/usr/bin/env bash
[[ "${1:-}" == -u ]] && { echo 0; exit 0; }
exec /usr/bin/id "$@"
EOF
cat >"$TMP/bin/nginx" <<'EOF'
#!/usr/bin/env bash
case "${1:-}" in
  -t) [[ "${NGINX_FAIL:-}" != 1 ]] || exit 1; exit 0 ;;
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
chmod +x "$TMP/bin/"*
export PATH="$TMP/bin:$PATH"

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

seed_panel_site() {
  rm -rf "$TMP/nginx"
  mkdir -p "$NGINX_SITES_AVAILABLE_DIR" "$NGINX_SITES_ENABLED_DIR" "$NGINX_CONF_D_DIR" \
    "$NGINX_SNIPPETS_DIR" "$NGINX_BACKUPS_DIR"
  printf '# AdminPanelAZ — vhost панели\nserver {\n    listen 443 ssl;\n    server_name %s;\n}\n' \
    "$DOMAIN" >"$NGINX_SITES_AVAILABLE_DIR/panel_example_com"
  ln -s "../sites-available/panel_example_com" "$NGINX_SITES_ENABLED_DIR/panel_example_com"
  printf 'DOMAIN=%s\nPUBLISH_MODE=nginx_le\nBEHIND_NGINX=true\nBACKEND_PORT=8000\nHTTPS_PUBLIC_PORT=443\nHTTP_ACME_PORT=80\n' \
    "$DOMAIN" >"$ENV_FILE"
  : >"$CALLS_LOG"
}

env_value() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2-; }

echo "[test] панель на nginx_le → HTTP без nginx: vhost снят, nginx остановлен"
seed_panel_site
rc=0
bash "$ROOT_DIR/scripts/nginx-setup.sh" --non-interactive --http >"$TMP/out" 2>&1 || rc=$?
[[ "$rc" -eq 0 ]] && ok "nginx-setup завершился успешно" || bad "код $rc: $(tail -3 "$TMP/out")"
[[ ! -e "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" ]] && ok "vhost панели удалён" \
  || bad "vhost панели остался"
[[ ! -e "$NGINX_SITES_ENABLED_DIR/panel_example_com" ]] && ok "симлинк vhost удалён" \
  || bad "симлинк в sites-enabled остался"
grep -q "stop nginx" "$CALLS_LOG" && ok "nginx остановлен" || bad "nginx не остановлен: $(tr '\n' ';' <"$CALLS_LOG")"
grep -q "disable nginx" "$CALLS_LOG" && ok "nginx убран из автозапуска" || bad "nginx не отключён в автозапуске"
[[ "$(env_value PUBLISH_MODE)" == "http_direct" ]] && ok "PUBLISH_MODE=http_direct" || bad "PUBLISH_MODE=$(env_value PUBLISH_MODE)"
[[ "$(env_value BEHIND_NGINX)" == "false" ]] && ok "BEHIND_NGINX=false" || bad "BEHIND_NGINX=$(env_value BEHIND_NGINX)"
[[ -z "$(env_value DOMAIN)" ]] && ok "DOMAIN убран из .env" || bad "DOMAIN остался: $(env_value DOMAIN)"

echo "[test] чужой сайт на сервере: nginx остаётся запущенным, но vhost панели снят"
seed_panel_site
printf 'server {\n    listen 80;\n    server_name shop.example;\n}\n' >"$NGINX_SITES_ENABLED_DIR/shop"
rc=0
bash "$ROOT_DIR/scripts/nginx-setup.sh" --non-interactive --http >"$TMP/out" 2>&1 || rc=$?
[[ "$rc" -eq 0 ]] && ok "nginx-setup завершился успешно" || bad "код $rc: $(tail -3 "$TMP/out")"
[[ ! -e "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" ]] && ok "vhost панели удалён" \
  || bad "vhost панели остался"
[[ -e "$NGINX_SITES_ENABLED_DIR/shop" ]] && ok "чужой сайт не тронут" || bad "чужой сайт удалён"
grep -q "stop nginx" "$CALLS_LOG" && bad "nginx остановлен при чужом сайте" || ok "nginx не остановлен"

echo "[test] сайт портала и include в чужом сайте уходят вместе с nginx-публикацией"
seed_panel_site
printf 'PORTAL_DOMAIN=portal.example.com\n' >>"$ENV_FILE"
printf '# AdminPanelAZ — Client portal\nserver {\n    listen 443 ssl;\n    server_name portal.example.com;\n}\n' \
  >"$NGINX_SITES_AVAILABLE_DIR/portal_example_com"
ln -s ../sites-available/portal_example_com "$NGINX_SITES_ENABLED_DIR/portal_example_com"
printf 'server {\n    listen 443 ssl;\n    server_name %s;\n    include snippets/adminpanelaz-panel_example_com-panel.conf;\n    include snippets/adminpanelaz-my_panel_example_com-panel.conf;\n}\n' \
  "$DOMAIN" >"$NGINX_SITES_AVAILABLE_DIR/shared"
: >"$NGINX_SNIPPETS_DIR/adminpanelaz-panel_example_com-panel.conf"
rc=0
bash "$ROOT_DIR/scripts/nginx-setup.sh" --non-interactive --http >"$TMP/out" 2>&1 || rc=$?
[[ "$rc" -eq 0 && ! -e "$NGINX_SITES_AVAILABLE_DIR/portal_example_com" && ! -L "$NGINX_SITES_ENABLED_DIR/portal_example_com" ]] \
  && ok "сайт портала снят" || bad "код $rc: $(tail -3 "$TMP/out")"
grep -q "stop nginx" "$CALLS_LOG" && ok "портал не считается чужим сайтом" || bad "nginx не остановлен"
! grep -q 'adminpanelaz-panel_example_com' "$NGINX_SITES_AVAILABLE_DIR/shared" && ok "include панели убран" || bad "include остался"
grep -q 'adminpanelaz-my_panel_example_com' "$NGINX_SITES_AVAILABLE_DIR/shared" && ok "include другого домена цел" || bad "удалён чужой include"

echo "[test] на домене панели стоит чужой сайт с тем же именем файла: не удаляется"
seed_panel_site
printf '# сайт владельца\nserver {\n    listen 443 ssl;\n    server_name %s;\n}\n' "$DOMAIN" >"$NGINX_SITES_AVAILABLE_DIR/panel_example_com"
bash "$ROOT_DIR/scripts/nginx-setup.sh" --non-interactive --http >"$TMP/out" 2>&1 || true
[[ -f "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" && -L "$NGINX_SITES_ENABLED_DIR/panel_example_com" ]] \
  && ok "чужой сайт на месте" || bad "чужой сайт удалён"
! grep -q "stop nginx" "$CALLS_LOG" && ok "nginx продолжает его отдавать" || bad "nginx остановлен"

echo "[test] смена домена в nginx-режиме: прежний сайт снят после успеха, при сбое остаётся"
printf 'cert\n' >"$TMP/c.pem"
publish_new() {
  rc=0
  DOMAIN=new.example.com SSL_CERT="$TMP/c.pem" SSL_KEY="$TMP/c.pem" SKIP_PANEL_RESTART=true \
    bash "$ROOT_DIR/scripts/nginx-setup.sh" --non-interactive --nginx-custom >"$TMP/out" 2>&1 || rc=$?
}
seed_panel_site
export NGINX_FAIL=1
publish_new
[[ "$rc" -ne 0 && -f "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" ]] && ok "сбой: прежний адрес работает" || bad "код $rc"
unset NGINX_FAIL
seed_panel_site
publish_new
[[ "$rc" -eq 0 && -f "$NGINX_SITES_AVAILABLE_DIR/new_example_com" ]] && ok "новый сайт стоит" || bad "код $rc: $(tail -3 "$TMP/out")"
[[ ! -e "$NGINX_SITES_AVAILABLE_DIR/panel_example_com" && ! -L "$NGINX_SITES_ENABLED_DIR/panel_example_com" ]] \
  && ok "прежний сайт снят" || bad "прежний сайт остался"
[[ -z "$(find "$NGINX_BACKUPS_DIR" -name '.apaz-install.*')" ]] && ok "временных копий не осталось" || bad "остались копии"

echo
echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
