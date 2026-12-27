#!/usr/bin/env bash
# Пакеты apt и общий вызов apt-get (ap_apt_get). Пакеты ставит install.sh (install_system_deps) и доустанавливает install.sh --update.
# Python (pythonX.Y, -venv, -dev) — scripts/python-runtime.sh, Node.js — scripts/node-runtime.sh.
# shellcheck disable=SC2034
ADMINPANELAZ_APT_PACKAGES=(python3-pip git curl build-essential ca-certificates pkg-config libffi-dev libssl-dev vnstat)
# Только RU-прокси: proxy_agent узнаёт через conntrack адреса клиентов за прокси.
# shellcheck disable=SC2034
ADMINPANELAZ_PROXY_APT_PACKAGES=(conntrack)

# apt-get, который ждёт чужую блокировку: на новом сервере в первые минуты идёт автообновление системы.
# DPkg::Lock::Timeout не действует на блокировку списков пакетов, поэтому update повторяется здесь.
APT_LOCK_WAIT_SECONDS="${APT_LOCK_WAIT_SECONDS:-300}"
APT_LOCK_RETRY_DELAY="${APT_LOCK_RETRY_DELAY:-5}"
ap_apt_get() {
  local out rc waited=0
  if [[ "${1:-}" != update ]]; then
    apt-get "$@" -o "DPkg::Lock::Timeout=${APT_LOCK_WAIT_SECONDS}"
    return
  fi
  while true; do
    rc=0
    out="$(LC_ALL=C apt-get "$@" 2>&1)" || rc=$?
    if ((rc == 0 || waited >= APT_LOCK_WAIT_SECONDS)) || [[ "$out" != *"Could not get lock"* ]]; then
      [[ -z "$out" ]] || printf '%s\n' "$out" >&2
      return "$rc"
    fi
    ((waited > 0)) || echo "apt занят другим процессом (обычно автообновление системы) — ждём до ${APT_LOCK_WAIT_SECONDS} с…" >&2
    sleep "$APT_LOCK_RETRY_DELAY"
    waited=$((waited + APT_LOCK_RETRY_DELAY))
  done
}
