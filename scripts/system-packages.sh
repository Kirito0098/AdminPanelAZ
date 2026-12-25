#!/usr/bin/env bash
# Пакеты apt установщика: их ставит install.sh (install_system_deps) и доустанавливает install.sh --update.
# Python (pythonX.Y, -venv, -dev) — scripts/python-runtime.sh, Node.js — scripts/node-runtime.sh.
# shellcheck disable=SC2034
ADMINPANELAZ_APT_PACKAGES=(python3-pip git curl build-essential ca-certificates pkg-config libffi-dev libssl-dev vnstat)
# Только RU-прокси: proxy_agent узнаёт через conntrack адреса клиентов за прокси.
# shellcheck disable=SC2034
ADMINPANELAZ_PROXY_APT_PACKAGES=(conntrack)
