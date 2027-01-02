#!/usr/bin/env bash
# Долгий откат после локального commit nginx и смены процесса.
set -euo pipefail
: "${HOST_GUARD_LOG:?Запускайте через run-shell-tests.sh}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export ENV_FILE="$TMP/env"
export TMP PATH="$TMP/bin:$PATH" APAZ_PUBLISH_JOURNAL="$TMP/journal"
export NGINX_SITES_AVAILABLE_DIR="$TMP/available" NGINX_SITES_ENABLED_DIR="$TMP/enabled"
export NGINX_BACKUPS_DIR="$TMP/backups" NGINX_CONF_D_DIR="$TMP/conf.d" APAZ_UFW_DIR="$TMP/ufw"
export NGINX_DEFAULT_DENY=0
mkdir -m 700 "$TMP"/{bin,available,enabled,journal,ufw}
printf 'DOMAIN=old\nOTHER=one\nDOMAIN=old2\n' >"$TMP/real"
ln -s real "$ENV_FILE"
cat >"$TMP/bin/systemctl" <<'EOF'
#!/usr/bin/env bash
echo "$*" >>"$TMP/services"
case "$1" in
  is-active|is-enabled) [[ ! -e "$TMP/stopped" ]] || { [[ "$1" == is-active ]] && echo inactive || echo disabled; exit 1; } ;;
esac
EOF
cat >"$TMP/bin/nginx" <<'EOF'
#!/usr/bin/env bash
[[ ! -e "$TMP/invalid" ]]
EOF
cat >"$TMP/bin/iptables" <<'EOF'
#!/usr/bin/env bash
case "$*" in
  '-t filter -S INPUT') cat "$TMP/rules" ;;
  '-t nat -S PREROUTING') : ;;
  '-C '*) exit 1 ;;
  '-A '*) echo "$*" >>"$TMP/rules" ;;
  *) exit 1 ;;
esac
EOF
cat >"$TMP/bin/iptables-restore" <<'EOF'
#!/usr/bin/env bash
[[ "$1" == --noflush ]] || exit 1
cat >>"$TMP/restored"
EOF
printf '#!/bin/sh\nexit 0\n' >"$TMP/bin/ufw"
chmod +x "$TMP/bin"/*
journal() { bash "$ROOT_DIR/scripts/publication-journal.sh" "$@"; }
# shellcheck source=scripts/nginx-common.sh
source "$ROOT_DIR/scripts/nginx-common.sh"
# shellcheck source=scripts/firewall-setup.sh
source "$ROOT_DIR/scripts/firewall-setup.sh"
chmod 755 "$APAZ_PUBLISH_JOURNAL"
if journal prepare; then exit 1; fi
chmod 700 "$APAZ_PUBLISH_JOURNAL"
journal prepare
nginx_common_init
nginx_env_set DOMAIN new
nginx_env_set PORTAL_DOMAIN portal
env_file_set "$ENV_FILE" OTHER two
journal prepare
printf 'old\n' >"$TMP/available/site"
ln -s ../available/site "$TMP/enabled/site"
ln -s old-missing "$TMP/enabled/new"
nginx_install_txn_remember_contents "$TMP/enabled/site"
printf 'changed\n' >"$TMP/enabled/site"
nginx_install_txn_commit
nginx_install_txn_remember_contents "$TMP/enabled/site"
nginx_install_txn_commit
nginx_install_site 'server {}' new
printf 'foreign\n' >"$TMP/enabled/foreign"
if (nginx_install_site 'server {}' foreign); then exit 1; fi
[[ "$(<"$TMP/enabled/foreign")" == foreign ]]
printf 'key\n' >"$TMP/key"
ln -s key "$TMP/key-link"
nginx_publish_record contents "$TMP/key-link" "$TMP/cert"
printf 'new\n' >"$TMP/key-link"
touch "$TMP/cert"
printf '%s\n' '-A INPUT -p tcp -m tcp --dport 8000 -j DROP' >"$TMP/rules"
firewall_publish_trial iptables 0 8000 0
printf '%s\n' '-A INPUT -s 10.1.1.1/32 -p tcp -m tcp --dport 8000 -j ACCEPT' >>"$TMP/rules"
nginx_publish_record nat '1 -i eth0 -p tcp -m tcp --dport 80 -j REDIRECT'
touch "$TMP/stopped" "$TMP/invalid"
if journal rollback; then exit 1; fi
rm "$TMP/invalid"
journal rollback
journal rollback
[[ -L "$TMP/env" && "$(env_file_get "$ENV_FILE" DOMAIN)" == old2 ]]
[[ "$(env_file_get "$ENV_FILE" OTHER)" == two && -z "$(env_file_get "$ENV_FILE" PORTAL_DOMAIN)" ]]
[[ -L "$TMP/enabled/site" && "$(<"$TMP/enabled/site")" == old ]]
[[ "$(readlink "$TMP/enabled/new")" == old-missing && ! -e "$TMP/available/new" ]]
[[ "$(<"$TMP/enabled/foreign")" == foreign && ! -e "$TMP/conf.d/adminpanelaz-privacy-log.conf" ]]
[[ "$(<"$TMP/key-link")" == key && -L "$TMP/key-link" && ! -e "$TMP/cert" ]]
grep -qx 'start nginx' "$TMP/services"
grep -qx 'enable nginx' "$TMP/services"
grep -qx -- '-I INPUT 1 -p tcp -m tcp --dport 8000 -j DROP' "$TMP/restored"
grep -qx -- '-D INPUT -p tcp --dport 8000 -j ACCEPT' "$TMP/restored"
grep -qx -- '-I PREROUTING 1 -i eth0 -p tcp -m tcp --dport 80 -j REDIRECT' "$TMP/restored"
if grep -q '10.1.1.1' "$TMP/restored"; then exit 1; fi

APAZ_PUBLISH_JOURNAL="$TMP/second"
mkdir -m 700 "$APAZ_PUBLISH_JOURNAL"
journal prepare
for file in "$TMP/ufw"/user{,6}.rules; do
  printf '### RULES ###\n### tuple ### deny tcp 8000 0.0.0.0/0 any 0.0.0.0/0 in\nold\n### END RULES ###\n' >"$file"
done
firewall_apply_direct_port 8000
for file in "$TMP/ufw"/user{,6}.rules; do
  sed -i 's/deny/allow/;s/old/new/;/^### END/i ### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\nssh' "$file"
done
journal rollback
for file in "$TMP/ufw"/user{,6}.rules; do
  grep -qx old "$file"
  grep -qx ssh "$file"
  if grep -qx new "$file"; then exit 1; fi
done
APAZ_PUBLISH_JOURNAL="$TMP/third"
mkdir -m 700 "$APAZ_PUBLISH_JOURNAL"
journal prepare
nginx_env_set DOMAIN confirmed
journal commit
journal commit
if journal rollback; then exit 1; fi
[[ "$(env_file_get "$ENV_FILE" DOMAIN)" == confirmed ]]
