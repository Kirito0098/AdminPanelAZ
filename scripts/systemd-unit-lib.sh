#!/usr/bin/env bash
# Общий рендер systemd unit из шаблона репо: корень установки, каталог состояния, пользователь и группа.
# Подключается install-systemd.sh, install-node-systemd.sh и install-proxy-systemd.sh — шаблон,
# каталог состояния и порт у каждой службы свои.

# systemd_unit_escape <значение> — экранирование для replacement в sed (\, &, |).
systemd_unit_escape() {
  local value="$1"
  if [[ "$value" == *$'\n'* || "$value" == *$'\r'* ]]; then
    echo "systemd-unit-lib: перевод строки в значении недопустим" >&2
    return 1
  fi
  printf '%s' "$value" | sed -e 's/[\\&|]/\\&/g'
}

# systemd_unit_render <шаблон> <заглушка state-dir в шаблоне> <state-dir> [sed-выражение…]
# UNIT_ROOT, INSTALL_USER и INSTALL_GROUP задаёт скрипт-установщик.
systemd_unit_render() {
  local template="$1" state_placeholder="$2" state_dir="$3"
  shift 3
  local unit_root user group state
  unit_root="$(systemd_unit_escape "$UNIT_ROOT")" || return 1
  state="$(systemd_unit_escape "$state_dir")" || return 1
  user="$(systemd_unit_escape "$INSTALL_USER")" || return 1
  group="$(systemd_unit_escape "$INSTALL_GROUP")" || return 1
  local -a sed_args=(
    -e "s|/opt/AdminPanelAZ|${unit_root}|g"
    -e "s|${state_placeholder}|${state}|g"
    -e "s|^User=root|User=${user}|"
    -e "s|^Group=root|Group=${group}|"
  )
  local expr
  for expr in "$@"; do
    sed_args+=(-e "$expr")
  done
  sed "${sed_args[@]}" "$template"
}
