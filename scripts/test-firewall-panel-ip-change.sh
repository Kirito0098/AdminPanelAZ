#!/usr/bin/env bash
# Смена IP панели: повторное применение firewall не должно оставлять разрешение старого IP (ufw)
# и DROP для нового IP панели (iptables — первое совпавшее правило решает судьбу пакета).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

RULES="$TMP_DIR/iptables"
: >"$RULES"
UFW_RULES="$TMP_DIR/ufw"

# shellcheck source=scripts/firewall-setup.sh
source "$ROOT_DIR/scripts/firewall-setup.sh"
set +e

# Функции перекрывают настоящие iptables/ufw: тест не может изменить файрвол сервера.
iptables() {
  local op="$1" chain="$2"
  shift 2
  [[ "$chain" == INPUT ]] || return 2
  local rule="$*" n
  case "$op" in
    -C) grep -qxF -- "$rule" "$RULES" ;;
    -A) printf '%s\n' "$rule" >>"$RULES" ;;
    -S)
      while IFS= read -r rule; do
        [[ -n "$rule" ]] && printf -- '-A INPUT %s\n' "$rule"
      done <"$RULES"
      ;;
    -D)
      n="$(grep -nxF -- "$rule" "$RULES" | head -1 | cut -d: -f1)"
      [[ -n "$n" ]] || return 1
      sed -i "${n}d" "$RULES"
      ;;
    *) return 2 ;;
  esac
}
netfilter-persistent() { return 0; }

# Модель ufw: строки «спецификация<TAB>комментарий». allow from/deny порта — отдельные правила;
# IPv4-адрес не даёт пары (v6), правило «со всех» — даёт.
ufw() {
  local comment="" spec fam
  case "$1" in
    status) echo "Status: active" ;;
    show)
      [[ "${2:-}" == added ]] || return 2
      echo "Added user rules (see 'ufw status' for running firewall):"
      awk -F '\t' '{ printf "ufw %s", $1; if ($2 != "") printf " comment '"'"'%s'"'"'", $2; print "" }' "$UFW_RULES"
      ;;
    allow | deny)
      spec="$*"
      if [[ "$spec" == *" comment "* ]]; then
        comment="${spec#* comment }"
        comment="${comment#\'}"
        comment="${comment%\'}"
        spec="${spec% comment *}"
      fi
      for fam in v4 v6; do
        [[ "$fam" == v4 || "$spec" != *" from "*.*.*.*" "* ]] || continue
        grep -qF "$spec"$'\t'"$comment" "$UFW_RULES" || printf '%s\t%s\n' "$spec" "$comment" >>"$UFW_RULES"
      done
      ;;
    --force)
      [[ "$2" == delete ]] || return 2
      shift 2
      [[ "$*" =~ ^[0-9]+$ ]] && return 2
      spec="$*"
      grep -qF "$spec"$'\t' "$UFW_RULES" || return 1
      awk -F '\t' -v s="$spec" '$1 != s' "$UFW_RULES" >"$UFW_RULES.new" && mv "$UFW_RULES.new" "$UFW_RULES"
      ;;
    reload | enable) return 0 ;;
    *) return 0 ;;
  esac
}

fail() {
  echo "  FAIL $*" >&2
  echo "  iptables:" >&2
  sed 's/^/    /' "$RULES" >&2
  echo "  ufw:" >&2
  [[ -f "$UFW_RULES" ]] && sed 's/^/    /' "$UFW_RULES" >&2
  exit 1
}

# Судьба пакета с адреса src по первому совпавшему правилу порта (как в netfilter).
iptables_verdict() {
  local port="$1" src="$2" line rest addr
  while IFS= read -r line; do
    rest="${line#-A INPUT }"
    [[ " $rest " == *" --dport ${port} "* ]] || continue
    case " $rest " in
      *" ! -s "*)
        addr="${rest#*! -s }"
        addr="${addr%% *}"
        [[ "$src" == "${addr%/32}" ]] && continue
        echo closed
        return
        ;;
      *" -s "*)
        addr="${rest#* -s }"
        addr="${addr%% *}"
        [[ "$src" == "${addr%/32}" ]] || continue
        echo closed
        return
        ;;
      *" -j DROP"*)
        echo closed
        return
        ;;
    esac
  done <"$RULES"
  echo open
}

ufw_has() { grep -qF "$1" "$UFW_RULES"; }
iptables_has() { grep -qxF -- "$1" "$RULES"; }

A=203.0.113.5
B=198.51.100.7

echo "[test] iptables: новый IP панели не режется DROP'ом прежнего IP"
: >"$RULES"
firewall_detect_tool() { echo iptables; }
firewall_apply_rules 0 9100 443 80 true false "$A" false 9101 >/dev/null 2>&1 || fail "первое применение упало"
[[ "$(iptables_verdict 9100 "$A")" == open ]] || fail "IP панели A должен быть допущен"
firewall_apply_rules 0 9100 443 80 true false "$B" false 9101 >/dev/null 2>&1 || fail "второе применение упало"
[[ "$(iptables_verdict 9100 "$B")" == open ]] || fail "новый IP панели B режется: осталось правило для A"
[[ "$(iptables_verdict 9100 "$A")" == closed ]] || fail "прежний IP панели A всё ещё допущен"
[[ "$(grep -c -- '--dport 9100' "$RULES")" == 1 ]] || fail "у порта 9100 должно остаться одно правило"
grep -qF -- "! -s $A" "$RULES" && fail "правило прежнего IP панели не удалено"
echo "  OK"

echo "[test] iptables: повторное применение с тем же IP не плодит правила"
firewall_apply_rules 0 9100 443 80 true false "$B" false 9101 >/dev/null 2>&1 || fail "повтор упал"
[[ "$(grep -c -- '--dport 9100' "$RULES")" == 1 ]] || fail "правило задублировалось"
echo "  OK"

echo "[test] iptables: порт proxy_agent тоже не режет новый IP панели"
: >"$RULES"
firewall_apply_rules 0 0 443 80 false false "$A" true 9101 >/dev/null 2>&1 || fail "первое применение упало"
firewall_apply_rules 0 0 443 80 false false "$B" true 9101 >/dev/null 2>&1 || fail "второе применение упало"
[[ "$(iptables_verdict 9101 "$B")" == open ]] || fail "новый IP панели режется на порту proxy"
[[ "$(iptables_verdict 9101 "$A")" == closed ]] || fail "прежний IP панели допущен на порту proxy"
echo "  OK"

echo "[test] iptables: без IP панели порт закрыт для всех, правило с прежним IP снято"
: >"$RULES"
firewall_apply_rules 0 9100 443 80 true false "$A" false 9101 >/dev/null 2>&1 || fail "первое применение упало"
firewall_apply_rules 0 9100 443 80 true false "" false 9101 >/dev/null 2>&1 || fail "применение без IP упало"
[[ "$(iptables_verdict 9100 "$A")" == closed ]] || fail "порт должен быть закрыт без IP панели"
[[ "$(iptables_verdict 9100 192.0.2.9)" == closed ]] || fail "порт должен быть закрыт для всех"
grep -qF -- "! -s" "$RULES" && fail "осталось правило с конкретным IP панели"
echo "  OK"

echo "[test] iptables: чужие правила не трогаются"
: >"$RULES"
printf '%s\n' \
  "-p tcp --dport 22 -j ACCEPT" \
  "-p tcp --dport 9100 -s 10.0.0.0/8 -j ACCEPT" \
  "-p udp --dport 9100 -j DROP" >"$RULES"
firewall_apply_rules 0 9100 443 80 true false "$A" false 9101 >/dev/null 2>&1 || fail "применение упало"
iptables_has "-p tcp --dport 22 -j ACCEPT" || fail "правило SSH удалено"
iptables_has "-p tcp --dport 9100 -s 10.0.0.0/8 -j ACCEPT" || fail "ручное ACCEPT-правило удалено"
iptables_has "-p udp --dport 9100 -j DROP" || fail "правило другого протокола удалено"
echo "  OK"

echo "[test] ufw: разрешение прежнего IP панели снимается при смене IP"
: >"$UFW_RULES"
firewall_detect_tool() { echo ufw; }
firewall_apply_rules 0 9100 443 80 true false "$A" false 9101 >/dev/null 2>&1 || fail "первое применение упало"
ufw_has "allow from $A to any port 9100 proto tcp" || fail "разрешение IP панели не добавлено"
firewall_apply_rules 0 9100 443 80 true false "$B" false 9101 >/dev/null 2>&1 || fail "второе применение упало"
ufw_has "allow from $A to any port 9100 proto tcp" && fail "разрешение прежнего IP панели не снято"
ufw_has "allow from $B to any port 9100 proto tcp" || fail "разрешение нового IP панели не добавлено"
ufw_has "deny 9100/tcp" || fail "порт агента не закрыт для остальных"
echo "  OK"

echo "[test] ufw: повторное применение с тем же IP не плодит разрешения"
firewall_apply_rules 0 9100 443 80 true false "$B" false 9101 >/dev/null 2>&1 || fail "повтор упал"
[[ "$(grep -cF "allow from $B to any port 9100 proto tcp" "$UFW_RULES")" == 1 ]] || fail "разрешение задублировалось"
echo "  OK"

echo "[test] ufw: порт proxy_agent тоже не оставляет прежний IP панели"
: >"$UFW_RULES"
firewall_apply_rules 0 0 443 80 false false "$A" true 9101 >/dev/null 2>&1 || fail "первое применение упало"
firewall_apply_rules 0 0 443 80 false false "$B" true 9101 >/dev/null 2>&1 || fail "второе применение упало"
ufw_has "allow from $A to any port 9101 proto tcp" && fail "разрешение прежнего IP панели на порту proxy не снято"
ufw_has "allow from $B to any port 9101 proto tcp" || fail "разрешение нового IP панели на порту proxy не добавлено"
echo "  OK"

echo "[test] ufw: без IP панели прежнее разрешение снимается, порт закрыт"
: >"$UFW_RULES"
firewall_apply_rules 0 9100 443 80 true false "$A" false 9101 >/dev/null 2>&1 || fail "первое применение упало"
firewall_apply_rules 0 9100 443 80 true false "" false 9101 >/dev/null 2>&1 || fail "применение без IP упало"
ufw_has "allow from" && fail "осталось разрешение с конкретного IP панели"
ufw_has "deny 9100/tcp" || fail "порт агента не закрыт"
echo "  OK"

echo "[test] ufw: чужие разрешения с других IP и портов не трогаются"
: >"$UFW_RULES"
printf '%s\t%s\n' "allow 22/tcp" "" "allow from $A to any port 8443 proto tcp" "my site" \
  "allow from $A to any port 9100 proto tcp" "my own rule" >"$UFW_RULES"
firewall_apply_rules 0 9100 443 80 true false "$A" false 9101 >/dev/null 2>&1 || fail "применение упало"
ufw_has "allow 22/tcp" || fail "правило SSH удалено"
ufw_has "allow from $A to any port 8443 proto tcp" || fail "правило другого порта удалено"
grep -qF "my own rule" "$UFW_RULES" || fail "правило с другим комментарием удалено"
echo "  OK"

echo "All firewall panel IP change checks passed."
