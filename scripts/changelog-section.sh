#!/usr/bin/env bash
# Печатает тело секции CHANGELOG.md для версии: заголовок «## [X.Y.Z] - дата» и всё до следующего «## [».
set -euo pipefail

ROOT_DIR="${ROOT_DIR:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)}"
CHANGELOG_FILE="${CHANGELOG_FILE:-$ROOT_DIR/CHANGELOG.md}"

if [[ "$#" -ne 1 || -z "${1:-}" ]]; then
  echo "ОШИБКА: укажите версию: vX.Y.Z или X.Y.Z" >&2
  exit 1
fi

version="${1#v}"
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "ОШИБКА: неверная версия '$1' (ожидается vX.Y.Z или X.Y.Z)" >&2
  exit 1
fi

if [[ ! -f "$CHANGELOG_FILE" ]]; then
  echo "ОШИБКА: файл CHANGELOG не найден: $CHANGELOG_FILE" >&2
  exit 1
fi

status=0
body="$(awk -v ver="$version" '
  BEGIN {
    gsub(/\./, "\\.", ver)
    found = 0
    inside = 0
  }
  {
    if (!inside && $0 ~ "^## \\[" ver "\\] - ") {
      inside = 1
      found = 1
      next
    }
    if (inside && $0 ~ /^## \[/) {
      exit
    }
    if (inside) {
      lines[++n] = $0
    }
  }
  END {
    if (!found) {
      exit 2
    }
    start = 1
    while (start <= n && lines[start] ~ /^[[:space:]]*$/) {
      start++
    }
    last = n
    while (last >= start && lines[last] ~ /^[[:space:]]*$/) {
      last--
    }
    for (i = start; i <= last; i++) {
      print lines[i]
    }
  }
' "$CHANGELOG_FILE")" || status=$?

if [[ "$status" -eq 2 ]]; then
  echo "ОШИБКА: в CHANGELOG.md нет секции «## [$version] - дата»" >&2
  exit 1
elif [[ "$status" -ne 0 ]]; then
  echo "ОШИБКА: не удалось прочитать $CHANGELOG_FILE" >&2
  exit 1
fi

if [[ -z "$body" ]]; then
  echo "ОШИБКА: секция CHANGELOG.md для версии $version пуста" >&2
  exit 1
fi

printf '%s\n' "$body"
