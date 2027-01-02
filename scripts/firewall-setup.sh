#!/usr/bin/env bash
# Настройка firewall при установке AdminPanelAZ (вызывается из install.sh)
set -euo pipefail

# shellcheck source=scripts/env-file.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/env-file.sh"

firewall_log() {
  echo "[firewall] $*"
}

firewall_warn() {
  echo "[firewall] ВНИМАНИЕ: $*" >&2
}

firewall_detect_tool() {
  if command -v ufw >/dev/null 2>&1; then
    echo "ufw"
  elif command -v iptables >/dev/null 2>&1; then
    echo "iptables"
  else
    echo "none"
  fi
}

firewall_validate_ports() {
  local backend_port="$1"
  local node_port="$2"
  local https_port="$3"
  local http_port="$4"
  local has_node="$5"
  local has_nginx="$6"
  local has_proxy="${7:-false}"
  local proxy_port="${8:-9101}"
  local -a ports=()
  local -a names=()

  if [[ "$backend_port" != "0" ]]; then
    ports+=("$backend_port")
    names+=("backend")
  fi
  if [[ "$has_nginx" == true ]]; then
    ports+=("$https_port")
    names+=("HTTPS")
    if [[ "$http_port" != "0" ]]; then
      ports+=("$http_port")
      names+=("HTTP (ACME)")
    fi
  fi
  if [[ "$has_node" == true && "$node_port" != "0" ]]; then
    ports+=("$node_port")
    names+=("node agent")
  fi
  if [[ "$has_proxy" == true && "$proxy_port" != "0" ]]; then
    ports+=("$proxy_port")
    names+=("proxy agent")
  fi

  local i j
  for ((i = 0; i < ${#ports[@]}; i++)); do
    for ((j = i + 1; j < ${#ports[@]}; j++)); do
      if [[ "${ports[$i]}" == "${ports[$j]}" ]]; then
        echo "Конфликт портов: ${names[$i]} и ${names[$j]} — оба используют порт ${ports[$i]}."
        return 1
      fi
    done
  done
  return 0
}

# Порты sshd: текущей SSH-сессии, из sshd -T, слушающих сокетов и ssh.socket; без данных — 22.
# При socket-активации порт слушает systemd, и в ss процесса sshd не видно.
firewall_ssh_ports() {
  local ports
  ports="$(
    {
      [[ -z "${SSH_CONNECTION:-}" ]] || awk '{print $4}' <<<"$SSH_CONNECTION"
      sshd -T 2>/dev/null | awk '$1 == "port" {print $2}'
      ss -Htlnp 2>/dev/null | awk '/"sshd"/ {n = split($4, a, ":"); print a[n]}'
      if systemctl is-active --quiet ssh.socket 2>/dev/null; then
        systemctl show -p Listen --value ssh.socket 2>/dev/null \
          | awk '/\(Stream\)/ {n = split($1, a, ":"); print a[n]}'
      fi
    } | grep -E '^[0-9]+$' | sort -un
  )" || true
  printf '%s\n' "${ports:-22}"
}

# firewall_check_ssh_not_closed <порт>... — порты, которые правила закроют.
firewall_check_ssh_not_closed() {
  local ssh_ports closed port
  ssh_ports="$(firewall_ssh_ports)"
  for closed in "$@"; do
    [[ "$closed" != "0" ]] || continue
    while IFS= read -r port; do
      if [[ "$closed" == "$port" ]]; then
        firewall_warn "Порт ${closed}/tcp занят SSH — правило firewall закрыло бы доступ к серверу. Выберите для панели или агента другой порт."
        return 1
      fi
    done <<<"$ssh_ports"
  done
  return 0
}

# Правило SSH остаётся и после удаления панели: ufw уже активен, и повторная установка SSH не добавит.
FIREWALL_UFW_SSH_COMMENT="SSH (AdminPanelAZ)"

# ufw включается с политикой deny для входящих: без разрешения SSH на сервер больше не войти.
# Правило SSH, заведённое пользователем (например, только со своего IP), не расширяем.
firewall_ufw_allow_ssh() {
  local added port
  added="$(ufw show added 2>/dev/null || true)"
  while IFS= read -r port; do
    if grep -Eq "^ufw (allow|limit) (.* )?(port ${port}|${port}(/tcp)?|OpenSSH|ssh)( |$)" <<<"$added"; then
      continue
    fi
    firewall_log "Разрешаю SSH (${port}/tcp) в ufw"
    ufw allow "${port}/tcp" comment "$FIREWALL_UFW_SSH_COMMENT" >/dev/null 2>&1 || \
      ufw allow "${port}/tcp" >/dev/null 2>&1 || true
  done <<<"$(firewall_ssh_ports)"
}

firewall_show_rules_summary() {
  local backend_port="$1"
  local node_port="$2"
  local https_port="$3"
  local http_port="$4"
  local has_node="$5"
  local has_nginx="$6"
  local panel_ip="${7:-}"
  local has_proxy="${8:-false}"
  local proxy_port="${9:-9101}"

  echo "  Планируемые правила firewall:"
  if [[ "$backend_port" != "0" ]]; then
    echo "    • Закрыть ${backend_port}/tcp с интернета (backend только на 127.0.0.1)"
  fi
  if [[ "$has_node" == true ]]; then
    if [[ -n "$panel_ip" ]]; then
      echo "    • Порт node agent ${node_port}/tcp — только с IP панели: ${panel_ip}"
    else
      echo "    • Закрыть ${node_port}/tcp с интернета (node agent)"
    fi
  fi
  if [[ "$has_proxy" == true ]]; then
    if [[ -n "$panel_ip" ]]; then
      echo "    • Порт proxy_agent ${proxy_port}/tcp — только с IP панели: ${panel_ip}"
    else
      echo "    • Закрыть ${proxy_port}/tcp с интернета (proxy_agent)"
    fi
  fi
  if [[ "$has_nginx" == true ]]; then
    echo "    • Открыть ${https_port}/tcp (HTTPS)"
    if [[ "$http_port" != "0" ]]; then
      echo "    • Открыть ${http_port}/tcp (HTTP, ACME / редирект)"
    fi
  fi
}

firewall_show_manual_instructions() {
  local backend_port="$1"
  local node_port="$2"
  local https_port="$3"
  local http_port="$4"
  local has_node="$5"
  local has_nginx="$6"
  local panel_ip="${7:-}"
  local has_proxy="${8:-false}"
  local proxy_port="${9:-9101}"

  firewall_warn "Автоматическая настройка firewall недоступна (нет ufw/iptables)."
  echo
  echo "Настройте firewall вручную (пример для ufw):"
  if [[ "$backend_port" != "0" ]]; then
    echo "  sudo ufw deny ${backend_port}/tcp comment 'AdminPanelAZ backend'"
  fi
  if [[ "$has_node" == true ]]; then
    if [[ -n "$panel_ip" ]]; then
      echo "  sudo ufw allow from ${panel_ip} to any port ${node_port} proto tcp comment 'AdminPanelAZ node agent'"
      echo "  sudo ufw deny ${node_port}/tcp comment 'AdminPanelAZ node agent'"
    else
      echo "  sudo ufw deny ${node_port}/tcp comment 'AdminPanelAZ node agent'"
    fi
  fi
  if [[ "$has_proxy" == true ]]; then
    if [[ -n "$panel_ip" ]]; then
      echo "  sudo ufw allow from ${panel_ip} to any port ${proxy_port} proto tcp comment 'AdminPanelAZ proxy agent'"
      echo "  sudo ufw deny ${proxy_port}/tcp comment 'AdminPanelAZ proxy agent'"
    else
      echo "  sudo ufw deny ${proxy_port}/tcp comment 'AdminPanelAZ proxy agent'"
    fi
  fi
  if [[ "$has_nginx" == true ]]; then
    echo "  sudo ufw allow ${https_port}/tcp comment 'AdminPanelAZ HTTPS'"
    echo "  sudo ufw allow ${http_port}/tcp comment 'AdminPanelAZ HTTP (ACME)'"
  fi
  echo "  sudo ufw allow OpenSSH   # до включения ufw, иначе SSH будет закрыт"
  echo "  sudo ufw enable   # если ufw ещё не активен"
  echo
  echo "Пример для iptables:"
  if [[ "$backend_port" != "0" ]]; then
    echo "  iptables -A INPUT -p tcp --dport ${backend_port} ! -s 127.0.0.1 -j DROP"
  fi
  if [[ "$has_node" == true && -n "$panel_ip" ]]; then
    echo "  iptables -A INPUT -p tcp --dport ${node_port} ! -s ${panel_ip} -j DROP"
  elif [[ "$has_node" == true ]]; then
    echo "  iptables -A INPUT -p tcp --dport ${node_port} -j DROP"
  fi
  if [[ "$has_proxy" == true && -n "$panel_ip" ]]; then
    echo "  iptables -A INPUT -p tcp --dport ${proxy_port} ! -s ${panel_ip} -j DROP"
  elif [[ "$has_proxy" == true ]]; then
    echo "  iptables -A INPUT -p tcp --dport ${proxy_port} -j DROP"
  fi
  if [[ "$has_nginx" == true ]]; then
    echo "  iptables -A INPUT -p tcp --dport ${https_port} -j ACCEPT"
    echo "  iptables -A INPUT -p tcp --dport ${http_port} -j ACCEPT"
  fi
}

# Порт, который открывал один режим публикации и закрывал другой: правило прежнего режима
# стоит выше в цепочке и срабатывает первым, поэтому его нужно убрать, а не перекрыть.
firewall_iptables_delete_all() {
  while iptables -C INPUT "$@" 2>/dev/null; do
    iptables -D INPUT "$@" || return 1
  done
}

firewall_iptables_open_port() {
  local port="$1"
  firewall_iptables_delete_all -p tcp --dport "$port" ! -s 127.0.0.1 -j DROP || return 1
  firewall_iptables_delete_all -p tcp --dport "$port" -j DROP || return 1
  if ! iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null; then
    iptables -A INPUT -p tcp --dport "$port" -j ACCEPT
  fi
}

firewall_iptables_close_port() {
  local port="$1"
  firewall_iptables_delete_all -p tcp --dport "$port" -j ACCEPT || return 1
  if ! iptables -C INPUT -p tcp --dport "$port" ! -s 127.0.0.1 -j DROP 2>/dev/null; then
    iptables -A INPUT -p tcp --dport "$port" ! -s 127.0.0.1 -j DROP
  fi
}

# firewall_ufw_delete_port <порт> <ALLOW|DENY> — правило для порта со всех адресов.
# Удаление по описанию снимает IPv4 и (v6) и работает на неактивном ufw, где status numbered пуст.
firewall_ufw_delete_port() {
  local port="$1" action="${2,,}"
  ufw --force delete "$action" "${port}/tcp" >/dev/null 2>&1 || [[ -z "${APAZ_PUBLISH_JOURNAL:-}" ]]
}

firewall_ufw_open_port() {
  local port="$1" comment="$2"
  firewall_ufw_delete_port "$port" DENY || return 1
  ufw allow "${port}/tcp" comment "$comment" >/dev/null 2>&1 || \
    ufw allow "${port}/tcp" >/dev/null 2>&1 || [[ -z "${APAZ_PUBLISH_JOURNAL:-}" ]]
}

firewall_ufw_close_port() {
  local port="$1" comment="$2"
  firewall_ufw_delete_port "$port" ALLOW || return 1
  ufw deny "${port}/tcp" comment "$comment" >/dev/null 2>&1 || \
    ufw deny "${port}/tcp" >/dev/null 2>&1 || [[ -z "${APAZ_PUBLISH_JOURNAL:-}" ]]
}

# Разрешения порта агента с конкретного IP панели. ufw проверяет все allow-правила, поэтому
# после смены IP панели прежнее разрешение продолжало бы пускать старый адрес: снимаем свои
# правила (точный порт и комментарий), не трогая ручные разрешения оператора.
firewall_ufw_delete_agent_allows() {
  local port="$1" comment="$2" added rule
  local -a words
  added="$(ufw show added 2>/dev/null || true)"
  while IFS= read -r rule; do
    [[ -n "$rule" ]] || continue
    read -ra words <<<"$rule"
    ufw --force delete "${words[@]}" >/dev/null 2>&1 || true
  done < <(grep -F "comment '${comment}'" <<<"$added" \
    | sed -n "s/^ufw \\(allow from [^ ]* to any port ${port} proto tcp\\) comment '.*'\$/\\1/p")
}

# Правила DROP порта агента ставит установщик: «не с IP панели» (! -s) или «со всех адресов».
# Первое совпавшее правило решает судьбу пакета, поэтому при смене IP панели старый вариант
# перекрывал бы новый. Снимаем только точные формы установщика для этого порта.
firewall_iptables_delete_agent_drops() {
  local port="$1" line rest
  local re="^-p tcp (-m tcp )?--dport ${port}( !? -s [^ ]+)? -j DROP$"
  while IFS= read -r line; do
    [[ "$line" == "-A INPUT "* ]] || continue
    rest="${line#-A INPUT }"
    [[ "$rest" =~ $re ]] || continue
    # shellcheck disable=SC2086 # раскладка правила из iptables -S на аргументы -D
    iptables -D INPUT $rest || return 1
  done < <(iptables -S INPUT 2>/dev/null || true)
}

firewall_apply_ufw_rules() {
  local backend_port="$1"
  local node_port="$2"
  local https_port="$3"
  local http_port="$4"
  local has_node="$5"
  local has_nginx="$6"
  local panel_ip="${7:-}"
  local has_proxy="${8:-false}"
  local proxy_port="${9:-9101}"

  local ufw_active=false
  if ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw_active=true
  else
    firewall_ufw_allow_ssh
  fi

  if [[ "$backend_port" != "0" ]]; then
    firewall_ufw_close_port "$backend_port" "AdminPanelAZ backend"
  fi

  if [[ "$has_node" == true ]]; then
    firewall_ufw_delete_agent_allows "$node_port" "AdminPanelAZ node agent"
    if [[ -n "$panel_ip" ]]; then
      ufw allow from "${panel_ip}" to any port "${node_port}" proto tcp \
        comment "AdminPanelAZ node agent" >/dev/null 2>&1 || \
        ufw allow from "${panel_ip}" to any port "${node_port}" proto tcp >/dev/null 2>&1 || true
    fi
    ufw deny "${node_port}/tcp" comment "AdminPanelAZ node agent" >/dev/null 2>&1 || \
      ufw deny "${node_port}/tcp" >/dev/null 2>&1 || true
  fi

  if [[ "$has_proxy" == true ]]; then
    firewall_ufw_delete_agent_allows "$proxy_port" "AdminPanelAZ proxy agent"
    if [[ -n "$panel_ip" ]]; then
      ufw allow from "${panel_ip}" to any port "${proxy_port}" proto tcp \
        comment "AdminPanelAZ proxy agent" >/dev/null 2>&1 || \
        ufw allow from "${panel_ip}" to any port "${proxy_port}" proto tcp >/dev/null 2>&1 || true
    fi
    ufw deny "${proxy_port}/tcp" comment "AdminPanelAZ proxy agent" >/dev/null 2>&1 || \
      ufw deny "${proxy_port}/tcp" >/dev/null 2>&1 || true
  fi

  if [[ "$has_nginx" == true ]]; then
    firewall_ufw_open_port "$https_port" "AdminPanelAZ HTTPS"
    if [[ "$http_port" != "0" ]]; then
      firewall_ufw_open_port "$http_port" "AdminPanelAZ HTTP (ACME)"
    fi
  fi

  if [[ "$ufw_active" == true ]]; then
    :
  elif [[ "${FIREWALL_ENABLE_UFW:-}" == "true" ]]; then
    firewall_log "Включение ufw..."
    ufw --force enable
  else
    firewall_warn "ufw установлен, но не активен. Правила (включая SSH) добавлены; включите: sudo ufw enable"
  fi

  ufw reload >/dev/null 2>&1 || true
}

firewall_apply_iptables_rules() {
  local backend_port="$1"
  local node_port="$2"
  local https_port="$3"
  local http_port="$4"
  local has_node="$5"
  local has_nginx="$6"
  local panel_ip="${7:-}"
  local has_proxy="${8:-false}"
  local proxy_port="${9:-9101}"

  if [[ "$backend_port" != "0" ]]; then
    firewall_iptables_close_port "$backend_port"
  fi

  if [[ "$has_node" == true ]]; then
    firewall_iptables_delete_agent_drops "$node_port" || return 1
    if [[ -n "$panel_ip" ]]; then
      iptables -A INPUT -p tcp --dport "$node_port" ! -s "$panel_ip" -j DROP
    else
      iptables -A INPUT -p tcp --dport "$node_port" -j DROP
    fi
  fi

  if [[ "$has_proxy" == true ]]; then
    firewall_iptables_delete_agent_drops "$proxy_port" || return 1
    if [[ -n "$panel_ip" ]]; then
      iptables -A INPUT -p tcp --dport "$proxy_port" ! -s "$panel_ip" -j DROP
    else
      iptables -A INPUT -p tcp --dport "$proxy_port" -j DROP
    fi
  fi

  if [[ "$has_nginx" == true ]]; then
    firewall_iptables_open_port "$https_port"
    if [[ "$http_port" != "0" ]]; then
      firewall_iptables_open_port "$http_port"
    fi
  fi

  if command -v netfilter-persistent >/dev/null 2>&1 || [[ -d /etc/iptables ]]; then
    firewall_persist_iptables_rules
  else
    firewall_warn "Сохраните правила iptables вручную (iptables-save > /etc/iptables/rules.v4)"
  fi
}

# При пробной публикации не трогаем SSH и состояние ufw, не сохраняем временные iptables на диск.
firewall_publish_trial() {
  local tool="$1" backend="$2" https="$3" http="$4" port
  local -a ports=()
  [[ "$tool" != none ]] || return 0
  for port in "$backend" "$https" "$http"; do
    [[ "$port" == 0 ]] || ports+=("$port")
  done
  ENV_FILE="$ENV_FILE" bash "$ROOT_DIR/scripts/publication-journal.sh" firewall "$tool" "${ports[@]}" || return 1
  if [[ "$backend" != 0 ]]; then
    "firewall_${tool}_close_port" "$backend" "AdminPanelAZ backend" || return 1
  fi
  "firewall_${tool}_open_port" "$https" "AdminPanelAZ HTTPS" || return 1
  if [[ "$http" != 0 ]]; then
    "firewall_${tool}_open_port" "$http" "AdminPanelAZ HTTP (ACME)" || return 1
  fi
  [[ "$tool" != ufw ]] || ufw reload
}

firewall_apply_direct_port() {
  local port="$1"
  local tool
  tool="$(firewall_detect_tool)"

  if [[ -n "${APAZ_PUBLISH_JOURNAL:-}" ]]; then
    firewall_publish_trial "$tool" 0 "$port" 0
    return $?
  fi
  case "$tool" in
    ufw)
      firewall_ufw_open_port "$port" "AdminPanelAZ direct publish"
      ufw reload >/dev/null 2>&1 || true
      ;;
    iptables)
      firewall_iptables_open_port "$port"
      firewall_persist_iptables_rules
      ;;
    none)
      firewall_warn "Откройте порт ${port}/tcp вручную (публикация без nginx)"
      ;;
  esac
}

firewall_apply_publish_mode() {
  local mode="$1"
  local backend_port="$2"
  local https_public_port="$3"
  local http_acme_port="$4"

  case "$mode" in
    nginx_le|nginx_selfsigned|nginx_custom)
      firewall_apply_rules "$backend_port" "0" "$https_public_port" "$http_acme_port" false true "" || return 1
      ;;
    uvicorn_le)
      firewall_apply_direct_port "$backend_port" || return 1
      # Let's Encrypt проверяет домен по порту 80 и при каждом продлении.
      firewall_apply_direct_port 80 || return 1
      ;;
    uvicorn_selfsigned|uvicorn_custom)
      firewall_apply_direct_port "$backend_port" || return 1
      ;;
    http_direct)
      firewall_apply_direct_port "$backend_port" || return 1
      ;;
    *)
      return 0
      ;;
  esac
}

firewall_apply_rules() {
  local backend_port="$1"
  local node_port="$2"
  local https_port="$3"
  local http_port="$4"
  local has_node="$5"
  local has_nginx="$6"
  local panel_ip="${7:-}"
  local has_proxy="${8:-false}"
  local proxy_port="${9:-9101}"

  if ! firewall_validate_ports "$backend_port" "$node_port" "$https_port" "$http_port" \
    "$has_node" "$has_nginx" "$has_proxy" "$proxy_port"; then
    return 1
  fi

  local -a closed_ports=("$backend_port")
  [[ "$has_node" != true ]] || closed_ports+=("$node_port")
  [[ "$has_proxy" != true ]] || closed_ports+=("$proxy_port")
  firewall_check_ssh_not_closed "${closed_ports[@]}" || return 1

  local tool
  tool="$(firewall_detect_tool)"

  if [[ -n "${APAZ_PUBLISH_JOURNAL:-}" && "$has_nginx" == true && "$has_node" == false && "$has_proxy" == false ]]; then
    firewall_publish_trial "$tool" "$backend_port" "$https_port" "$http_port"
    return $?
  fi
  case "$tool" in
    ufw)
      firewall_log "Применение правил через ufw..."
      firewall_apply_ufw_rules "$backend_port" "$node_port" "$https_port" "$http_port" \
        "$has_node" "$has_nginx" "$panel_ip" "$has_proxy" "$proxy_port"
      firewall_log "Правила ufw применены."
      ;;
    iptables)
      firewall_log "Применение правил через iptables..."
      firewall_apply_iptables_rules "$backend_port" "$node_port" "$https_port" "$http_port" \
        "$has_node" "$has_nginx" "$panel_ip" "$has_proxy" "$proxy_port"
      firewall_log "Правила iptables применены."
      ;;
    none)
      firewall_show_manual_instructions "$backend_port" "$node_port" "$https_port" "$http_port" \
        "$has_node" "$has_nginx" "$panel_ip" "$has_proxy" "$proxy_port"
      return 0
      ;;
  esac
  return 0
}

firewall_env_get() {
  local value
  value="$(env_file_get "$1" "$2")"
  if [[ -n "$value" ]]; then
    printf '%s' "$value"
  else
    printf '%s' "${3:-}"
  fi
}

firewall_env_bool() {
  env_bool_is_true "$1"
}

firewall_resolve_uninstall_params() {
  local root_dir="$1"
  local backend_env="$root_dir/backend/.env"
  local node_env="$root_dir/backend/node_agent.env"
  local proxy_env="$root_dir/backend/proxy_agent.env"

  FIREWALL_UNINSTALL_BACKEND_PORT="$(firewall_env_get "$backend_env" BACKEND_PORT "8000")"
  FIREWALL_UNINSTALL_NODE_PORT="$(firewall_env_get "$node_env" NODE_AGENT_PORT "")"
  if [[ -z "$FIREWALL_UNINSTALL_NODE_PORT" ]]; then
    FIREWALL_UNINSTALL_NODE_PORT="$(firewall_env_get "$backend_env" NODE_AGENT_PORT "9100")"
  fi
  FIREWALL_UNINSTALL_PROXY_PORT="$(firewall_env_get "$proxy_env" PROXY_AGENT_PORT "9101")"
  FIREWALL_UNINSTALL_HTTPS_PORT="$(firewall_env_get "$backend_env" HTTPS_PUBLIC_PORT "443")"
  FIREWALL_UNINSTALL_HTTP_PORT="$(firewall_env_get "$backend_env" HTTP_ACME_PORT "80")"

  local behind_nginx
  behind_nginx="$(firewall_env_get "$backend_env" BEHIND_NGINX "false")"
  local domain
  domain="$(firewall_env_get "$backend_env" DOMAIN "")"
  FIREWALL_UNINSTALL_HAS_NGINX=false
  if firewall_env_bool "$behind_nginx" || [[ -n "$domain" ]]; then
    FIREWALL_UNINSTALL_HAS_NGINX=true
  fi

  FIREWALL_UNINSTALL_HAS_NODE=false
  if [[ -f "$node_env" ]] || [[ -n "$(firewall_env_get "$backend_env" NODE_AGENT_PORT "")" ]]; then
    FIREWALL_UNINSTALL_HAS_NODE=true
  fi

  FIREWALL_UNINSTALL_HAS_PROXY=false
  if [[ -f "$proxy_env" ]]; then
    FIREWALL_UNINSTALL_HAS_PROXY=true
  fi

  FIREWALL_UNINSTALL_HAS_CONTROLLER=false
  if [[ -f "$backend_env" ]] && [[ -n "$(firewall_env_get "$backend_env" BACKEND_PORT "")" ]]; then
    FIREWALL_UNINSTALL_HAS_CONTROLLER=true
  fi
  if [[ "$FIREWALL_UNINSTALL_HAS_CONTROLLER" != true ]]; then
    FIREWALL_UNINSTALL_BACKEND_PORT="0"
  fi

  local allowed_ips
  allowed_ips="$(firewall_env_get "$node_env" NODE_AGENT_ALLOWED_IPS "")"
  if [[ -z "$allowed_ips" ]]; then
    allowed_ips="$(firewall_env_get "$proxy_env" PROXY_AGENT_ALLOWED_IPS "")"
  fi
  FIREWALL_UNINSTALL_PANEL_IP="${allowed_ips%%,*}"
  FIREWALL_UNINSTALL_PANEL_IP="${FIREWALL_UNINSTALL_PANEL_IP%%/*}"
}

firewall_persist_iptables_rules() {
  if command -v netfilter-persistent >/dev/null 2>&1; then
    netfilter-persistent save >/dev/null 2>&1 || true
  elif [[ -d /etc/iptables ]]; then
    iptables-save > /etc/iptables/rules.v4 2>/dev/null || true
  fi
}

firewall_iptables_delete_if_present() {
  if iptables -C INPUT "$@" 2>/dev/null; then
    iptables -D INPUT "$@"
    return 0
  fi
  return 1
}

firewall_remove_iptables_rules() {
  local backend_port="$1"
  local node_port="$2"
  local https_port="$3"
  local http_port="$4"
  local has_node="$5"
  local has_nginx="$6"
  local panel_ip="${7:-}"
  local has_proxy="${8:-false}"
  local proxy_port="${9:-9101}"

  if ! command -v iptables >/dev/null 2>&1; then
    firewall_log "iptables не найден — пропуск удаления правил iptables"
    return 0
  fi

  local removed=0

  if [[ "$backend_port" != "0" ]]; then
    if firewall_iptables_delete_if_present -p tcp --dport "$backend_port" ! -s 127.0.0.1 -j DROP; then
      firewall_log "Удалено правило iptables: DROP backend ${backend_port}/tcp (не localhost)"
      removed=1
    fi
  fi

  if [[ "$has_node" == true ]]; then
    if [[ -n "$panel_ip" ]]; then
      if firewall_iptables_delete_if_present -p tcp --dport "$node_port" ! -s "$panel_ip" -j DROP; then
        firewall_log "Удалено правило iptables: DROP node ${node_port}/tcp (не ${panel_ip})"
        removed=1
      fi
    fi
    if firewall_iptables_delete_if_present -p tcp --dport "$node_port" -j DROP; then
      firewall_log "Удалено правило iptables: DROP node ${node_port}/tcp"
      removed=1
    fi
  fi

  if [[ "$has_proxy" == true ]]; then
    if [[ -n "$panel_ip" ]]; then
      if firewall_iptables_delete_if_present -p tcp --dport "$proxy_port" ! -s "$panel_ip" -j DROP; then
        firewall_log "Удалено правило iptables: DROP proxy ${proxy_port}/tcp (не ${panel_ip})"
        removed=1
      fi
    fi
    if firewall_iptables_delete_if_present -p tcp --dport "$proxy_port" -j DROP; then
      firewall_log "Удалено правило iptables: DROP proxy ${proxy_port}/tcp"
      removed=1
    fi
  fi

  if [[ "$has_nginx" == true ]]; then
    if firewall_iptables_delete_if_present -p tcp --dport "$https_port" -j ACCEPT; then
      firewall_log "Удалено правило iptables: ACCEPT HTTPS ${https_port}/tcp"
      removed=1
    fi
    if firewall_iptables_delete_if_present -p tcp --dport "$http_port" -j ACCEPT; then
      firewall_log "Удалено правило iptables: ACCEPT HTTP ${http_port}/tcp"
      removed=1
    fi
  fi

  if [[ "$removed" -eq 1 ]]; then
    firewall_persist_iptables_rules
    firewall_log "Правила iptables AdminPanelAZ удалены."
  else
    firewall_log "Правила iptables AdminPanelAZ не найдены."
  fi
}

firewall_remove_ufw_rules() {
  if ! command -v ufw >/dev/null 2>&1; then
    firewall_log "ufw не найден — пропуск удаления правил ufw"
    return 0
  fi

  firewall_log "Удаление правил ufw AdminPanelAZ..."
  # ufw show added видит правила и на неактивном ufw; удаление по описанию снимает IPv4 и (v6).
  local added rules rule removed=false
  local -a words
  added="$(ufw show added 2>/dev/null || true)"
  rules="$(grep "comment '[^']*AdminPanelAZ" <<<"$added" \
    | grep -vF "comment '${FIREWALL_UFW_SSH_COMMENT}'" \
    | sed -n "s/^ufw \(.*\) comment '[^']*'\$/\1/p" || true)"
  while IFS= read -r rule; do
    [[ -n "$rule" ]] || continue
    read -ra words <<<"$rule"
    ufw --force delete "${words[@]}" >/dev/null 2>&1 && removed=true
  done <<<"$rules"
  if [[ "$removed" == true ]]; then
    ufw reload >/dev/null 2>&1 || true
    firewall_log "Правила ufw AdminPanelAZ удалены."
  else
    firewall_log "Правила ufw AdminPanelAZ не найдены."
  fi
  if grep -qF "comment '${FIREWALL_UFW_SSH_COMMENT}'" <<<"$added"; then
    firewall_log "Правило SSH в ufw оставлено: без него ufw закрыл бы доступ к серверу."
  fi
}

firewall_remove_rules_from_env() {
  local root_dir="$1"

  firewall_resolve_uninstall_params "$root_dir"
  firewall_remove_ufw_rules
  firewall_remove_iptables_rules \
    "$FIREWALL_UNINSTALL_BACKEND_PORT" \
    "$FIREWALL_UNINSTALL_NODE_PORT" \
    "$FIREWALL_UNINSTALL_HTTPS_PORT" \
    "$FIREWALL_UNINSTALL_HTTP_PORT" \
    "$FIREWALL_UNINSTALL_HAS_NODE" \
    "$FIREWALL_UNINSTALL_HAS_NGINX" \
    "$FIREWALL_UNINSTALL_PANEL_IP" \
    "${FIREWALL_UNINSTALL_HAS_PROXY:-false}" \
    "${FIREWALL_UNINSTALL_PROXY_PORT:-9101}"
}
