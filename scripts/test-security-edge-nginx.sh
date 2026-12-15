#!/usr/bin/env bash
# Edge security findings: nginx privacy log on subpath, small default body size, CORS cleanup.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ENV_FILE="$TMP/.env"
: >"$ENV_FILE"
export NGINX_CONF_D_DIR="$TMP/conf.d"
export NGINX_SNIPPETS_DIR="$TMP/snippets"
export NGINX_BACKUPS_DIR="$TMP/backups"
# shellcheck source=scripts/nginx-common.sh
source "$ROOT_DIR/scripts/nginx-common.sh"
nginx_common_init

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

assert_contains() {
  local file="$1" needle="$2" label="$3"
  if [[ -f "$file" ]] && grep -qF "$needle" "$file"; then
    ok "$label"
  else
    bad "$label"
  fi
}

assert_not_contains() {
  local file="$1" needle="$2" label="$3"
  if [[ -f "$file" ]] && ! grep -qF "$needle" "$file"; then
    ok "$label"
  else
    bad "$label"
  fi
}

SUBPATH_SRC="$ROOT_DIR/deploy/nginx/adminpanelaz-subpath.conf.template"
PANEL_SRC="$ROOT_DIR/deploy/nginx/adminpanelaz.conf.template"
PORTAL_SRC="$ROOT_DIR/deploy/nginx/adminpanelaz-portal.conf.template"

echo "[test] small server body limits and dedicated upload locations"
assert_contains "$PANEL_SRC" "client_max_body_size 16m;" "panel server default is 16m"
assert_contains "$PORTAL_SRC" "client_max_body_size 1m;" "portal server default is 1m"
ROOT_BLOCKS="$TMP/root-blocks"
nginx_root_panel_location_blocks 8000 >"$ROOT_BLOCKS"
assert_contains "$ROOT_BLOCKS" "location = /api/backups/upload" "root has backup upload location"
assert_contains "$ROOT_BLOCKS" "location = /api/awg2/restore" "root has awg2 restore location"
assert_contains "$ROOT_BLOCKS" "location = /api/configs/import" "root has csv import location"
assert_contains "$ROOT_BLOCKS" "client_max_body_size 210m;" "root upload location raises limit"

echo "[test] subpath privacy log and body limits"
assert_contains "$SUBPATH_SRC" "access_log /var/log/nginx/adminpanelaz.access.log adminpanelaz_privacy;" "subpath uses privacy log"
assert_contains "$SUBPATH_SRC" "client_max_body_size 16m;" "subpath default panel limit is 16m"
assert_contains "$SUBPATH_SRC" "location = __ACCESS_PATH__/api/backups/upload" "subpath upload location"

echo "[test] subpath snippet install creates privacy log"
cat >"$ENV_FILE" <<'EOF'
BACKEND_PORT=8000
CLOUDFLARE_PROXY_ENABLED=false
CLOUDFLARE_ORIGIN_LOCK=false
EOF
nginx_install_subpath_snippet "/panel" "8000" "panel.example.com" >"$TMP/install.log" 2>&1
SNIPPET="$NGINX_SNIPPETS_DIR/adminpanelaz-panel_example_com-panel.conf"
assert_contains "$SNIPPET" "access_log /var/log/nginx/adminpanelaz.access.log adminpanelaz_privacy;" "installed snippet uses privacy log"
LIB_LOG="$NGINX_CONF_D_DIR/adminpanelaz-privacy-log.conf"
assert_contains "$LIB_LOG" 'map $request_uri $adminpanelaz_log_uri_path' "privacy log installed with snippet"

echo "[test] CORS does not add portal origin or http downgrade"
: >"$ENV_FILE"
nginx_update_cors_for_domain "panel.example.com" "https" 443
assert_contains "$ENV_FILE" "https://panel.example.com" "panel https origin kept"
assert_not_contains "$ENV_FILE" "http://panel.example.com" "http downgrade not added"
assert_not_contains "$ENV_FILE" "portal.example.com" "portal not in CORS panel origins"
if grep -q "nginx_cors_add_portal_origins" "$ROOT_DIR/scripts/nginx-common.sh"; then
  bad "portal CORS adder still present"
else
  ok "portal CORS adder removed"
fi

echo
echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
