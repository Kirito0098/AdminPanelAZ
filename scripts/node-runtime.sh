#!/usr/bin/env bash
# Node.js для сборки интерфейса: одна реализация для установщика (install.sh) и обновления
# (scripts/adminpanel-menu.sh, scripts/full-update.sh). Не запускать напрямую — source.
# Сообщения идут через функции вызывающего: log/die установщика или ui_info/ui_fail меню.

# shellcheck source=scripts/system-packages.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/system-packages.sh"

node_runtime_log() {
  if declare -F log >/dev/null 2>&1; then log "$*"; else ui_info "$*"; fi
}

# В установщике die прерывает установку, в обновлении решает вызывающий (код 1).
node_runtime_fail() {
  if declare -F die >/dev/null 2>&1; then die "$*"; else ui_fail "$*"; fi
}

# Node 20 больше не поддерживается; ставим актуальную LTS.
NODE_MIN_MAJOR=22
NODE_INSTALL_MAJOR=24
NODESOURCE_KEY_URL="https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key"
NODESOURCE_KEY_FINGERPRINT="6F71F525282841EEDAF851B42F59B5F99B1BE0B4"
NODESOURCE_KEYRING="${NODESOURCE_KEYRING:-/usr/share/keyrings/nodesource.gpg}"
NODESOURCE_APT_SOURCES="${NODESOURCE_APT_SOURCES:-/etc/apt/sources.list.d/nodesource.sources}"
NODESOURCE_APT_PIN="${NODESOURCE_APT_PIN:-/etc/apt/preferences.d/nodejs}"

node_major_version() {
  if ! command -v node >/dev/null 2>&1; then
    echo 0
    return
  fi
  node -v | sed 's/^v//' | cut -d. -f1
}

# Мажорная версия nodejs, которую предлагает apt (0 — нет кандидата).
node_apt_candidate_major() {
  local candidate
  candidate="$(apt-cache policy nodejs 2>/dev/null | awk '/Candidate:/ {print $2; exit}')"
  candidate="${candidate#*:}"
  if [[ "$candidate" =~ ^([0-9]+)\. ]]; then
    echo "${BASH_REMATCH[1]}"
  else
    echo 0
  fi
}

# Репозиторий NodeSource для apt вместо их setup-скрипта через curl | bash: скачанный ключ принимается
# только с известным отпечатком, apt проверяет им пакеты (Signed-By).
nodesource_add_repo() {
  local tmp fingerprint
  command -v gpg >/dev/null 2>&1 || ap_apt_get install -y gnupg || return 1
  tmp="$(mktemp -d)"
  if ! curl -fsSL "$NODESOURCE_KEY_URL" >"$tmp/key.asc"; then
    rm -rf "$tmp"
    node_runtime_fail "Не удалось скачать ключ NodeSource: $NODESOURCE_KEY_URL"
    return 1
  fi
  mkdir -m 700 "$tmp/gnupg"
  fingerprint="$(GNUPGHOME="$tmp/gnupg" gpg --batch --with-colons --show-keys "$tmp/key.asc" 2>/dev/null \
    | awk -F: '$1 == "fpr" {print $10; exit}')"
  if [[ "$fingerprint" != "$NODESOURCE_KEY_FINGERPRINT" ]]; then
    rm -rf "$tmp"
    node_runtime_fail "Ключ NodeSource не совпал с ожидаемым (${NODESOURCE_KEY_FINGERPRINT}, получен: ${fingerprint:-нет}) — репозиторий не подключён"
    return 1
  fi
  mkdir -p "$(dirname "$NODESOURCE_KEYRING")"
  GNUPGHOME="$tmp/gnupg" gpg --batch --yes --dearmor -o "$NODESOURCE_KEYRING" "$tmp/key.asc"
  chmod 644 "$NODESOURCE_KEYRING"
  rm -rf "$tmp"
  rm -f "$(dirname "$NODESOURCE_APT_SOURCES")/nodesource.list"
  cat >"$NODESOURCE_APT_SOURCES" <<EOF
Types: deb
URIs: https://deb.nodesource.com/node_${NODE_INSTALL_MAJOR}.x
Suites: nodistro
Components: main
Signed-By: ${NODESOURCE_KEYRING}
EOF
  printf 'Package: nodejs\nPin: origin deb.nodesource.com\nPin-Priority: 600\n' >"$NODESOURCE_APT_PIN"
  ap_apt_get update -qq
}

# Есть и поддерживаемый Node.js, и npm: старая версия с npm собирает интерфейс с ошибками.
node_runtime_ready() {
  [[ "$(node_major_version)" -ge "$NODE_MIN_MAJOR" ]] && command -v npm >/dev/null 2>&1
}

install_nodejs() {
  local major
  major="$(node_major_version)"
  if node_runtime_ready; then
    node_runtime_log "Node.js $(node -v) — OK"
    return 0
  fi

  if [[ "$major" -ge "$NODE_MIN_MAJOR" ]]; then
    node_runtime_log "Node.js $(node -v) есть, но нет npm — установка..."
  elif [[ "$major" -gt 0 ]]; then
    node_runtime_log "Node.js $(node -v) больше не поддерживается (нужен ${NODE_MIN_MAJOR}+), обновление..."
  else
    node_runtime_log "Установка Node.js ${NODE_INSTALL_MAJOR}..."
  fi

  if [[ "$(node_apt_candidate_major)" -ge "$NODE_MIN_MAJOR" ]]; then
    # nodejs из NodeSource уже содержит npm, и пакет npm Debian с ним конфликтует.
    ap_apt_get install -y nodejs || true
    command -v npm >/dev/null 2>&1 || ap_apt_get install -y npm || true
    if node_runtime_ready; then
      node_runtime_log "Node.js $(node -v) установлен из apt"
      return 0
    fi
  fi

  node_runtime_log "Подключение репозитория NodeSource (Node.js ${NODE_INSTALL_MAJOR}.x)..."
  nodesource_add_repo || return 1
  ap_apt_get install -y nodejs || true
  if ! node_runtime_ready; then
    node_runtime_fail "Не удалось установить Node.js ${NODE_MIN_MAJOR}+ (текущая версия: $(node -v 2>/dev/null || echo 'нет'))"
    return 1
  fi
  node_runtime_log "Node.js $(node -v) установлен"
}
