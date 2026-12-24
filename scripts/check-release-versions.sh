#!/usr/bin/env bash
# Сверяет версию панели из frontend/package.json с lock-файлом, README.md, CHANGELOG.md, node agent и тегом.
# Сообщает обо всех расхождениях сразу и выходит с кодом 1, если хотя бы одно найдено.
# --allow-unreleased — секция «## [Unreleased]» в CHANGELOG.md допустима (обычный PR в main, не релиз);
# с --tag не действует: в выпущенной версии такой секции быть не должно.
set -euo pipefail

ROOT_DIR="${ROOT_DIR:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)}"

tag=""
allow_unreleased=false
while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --tag)
      if [[ "$#" -lt 2 || -z "${2:-}" ]]; then
        echo "ОШИБКА: --tag требует значение vX.Y.Z" >&2
        exit 1
      fi
      tag="$2"
      shift 2
      ;;
    --tag=*)
      tag="${1#--tag=}"
      shift
      ;;
    --allow-unreleased)
      allow_unreleased=true
      shift
      ;;
    *)
      echo "ОШИБКА: неизвестный аргумент: $1" >&2
      exit 1
      ;;
  esac
done

errors=()
add_error() {
  errors+=("$1")
}

check_value() {
  if [[ -z "$2" ]]; then
    add_error "$1: не найдено, ожидается '$3'"
  elif [[ "$2" != "$3" ]]; then
    add_error "$1: '$2', ожидается '$3'"
  fi
}

pkg="$ROOT_DIR/frontend/package.json"
if [[ ! -f "$pkg" ]]; then
  echo "ОШИБКА: не найден frontend/package.json в $ROOT_DIR" >&2
  exit 1
fi
version="$(sed -nE 's/^[[:space:]]*"version"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/p' "$pkg" | head -n1)"
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "ОШИБКА: в frontend/package.json не найдена версия X.Y.Z" >&2
  exit 1
fi
version_re="${version//./\\.}"

lock="$ROOT_DIR/frontend/package-lock.json"
if [[ ! -f "$lock" ]]; then
  add_error "frontend/package-lock.json: файл не найден"
else
  lock_top="$(sed -nE 's/^  "version"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/p' "$lock" | head -n1)"
  lock_pkg="$(awk '
    /^    "": \{/ { in_root = 1; next }
    in_root && /^      "version": "/ {
      line = $0
      sub(/^      "version": "/, "", line)
      sub(/".*$/, "", line)
      print line
      exit
    }
    in_root && /^    \}/ { in_root = 0 }
  ' "$lock")"
  check_value "frontend/package-lock.json: верхнеуровневый version" "$lock_top" "$version"
  check_value "frontend/package-lock.json: packages[\"\"].version" "$lock_pkg" "$version"
fi

readme="$ROOT_DIR/README.md"
node_version=""
if [[ ! -f "$readme" ]]; then
  add_error "README.md: файл не найден"
else
  badge_panel="$(sed -nE 's/.*Панель-([0-9]+\.[0-9]+\.[0-9]+).*/\1/p' "$readme" | head -n1)"
  check_value "README.md: бейдж панели (Панель-X.Y.Z)" "$badge_panel" "$version"

  current_line="$(grep -m1 'Текущая версия' "$readme" || true)"
  if [[ -z "$current_line" ]]; then
    add_error "README.md: строка «Текущая версия» не найдена"
  else
    panel_current="$(printf '%s\n' "$current_line" | sed -nE 's/.*панель ([0-9]+\.[0-9]+\.[0-9]+).*/\1/p')"
    check_value "README.md: строка «Текущая версия» (панель)" "$panel_current" "$version"
  fi

  release_line="$(grep -m1 -E '^> \*\*В [0-9]+\.[0-9]+\.[0-9]+:\*\*' "$readme" || true)"
  if [[ -z "$release_line" ]]; then
    add_error "README.md: строка текущего релиза «В X.Y.Z» не найдена"
  else
    panel_release="$(printf '%s\n' "$release_line" | sed -nE 's/^> \*\*В ([0-9]+\.[0-9]+\.[0-9]+):\*\*.*/\1/p')"
    check_value "README.md: строка текущего релиза «В X.Y.Z» (панель)" "$panel_release" "$version"
  fi
fi

health="$ROOT_DIR/backend/app/services/node_health.py"
if [[ ! -f "$health" ]]; then
  add_error "backend/app/services/node_health.py: файл не найден"
else
  node_version="$(sed -nE 's/^NODE_AGENT_VERSION[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/p' "$health" | head -n1)"
  if [[ -z "$node_version" ]]; then
    add_error "backend/app/services/node_health.py: не найдена константа NODE_AGENT_VERSION"
  fi
fi

if [[ -f "$readme" && -n "$node_version" ]]; then
  node_badge="$(sed -nE 's/.*Node_agent-([0-9]+\.[0-9]+\.[0-9]+).*/\1/p' "$readme" | head -n1)"
  check_value "README.md: бейдж Node_agent" "$node_badge" "$node_version"

  install_line="$(grep -m1 'отображалась версия' "$readme" || true)"
  if [[ -z "$install_line" ]]; then
    add_error "README.md: строка «отображалась версия **A.B.C**» (node agent) не найдена"
  else
    install_ver="$(printf '%s\n' "$install_line" | sed -nE 's/.*отображалась версия \*\*([0-9]+\.[0-9]+\.[0-9]+)\*\*.*/\1/p')"
    check_value "README.md: строка «отображалась версия» (node agent)" "$install_ver" "$node_version"
  fi

  section_line="$(grep -m1 -E '^- \*\*Node agent\*\* — \*\*' "$readme" || true)"
  if [[ -z "$section_line" ]]; then
    add_error "README.md: строка «- **Node agent** — **A.B.C**» не найдена"
  else
    section_ver="$(printf '%s\n' "$section_line" | sed -nE 's/^- \*\*Node agent\*\* — \*\*([0-9]+\.[0-9]+\.[0-9]+)\*\*.*/\1/p')"
    check_value "README.md: строка «Node agent» (текущая версия агента)" "$section_ver" "$node_version"
  fi

  if [[ -n "$current_line" ]]; then
    node_current="$(printf '%s\n' "$current_line" | sed -nE 's/.*node agent ([0-9]+\.[0-9]+\.[0-9]+).*/\1/p')"
    check_value "README.md: строка «Текущая версия» (node agent)" "$node_current" "$node_version"
  fi

  if [[ -n "$release_line" ]]; then
    node_release="$(printf '%s\n' "$release_line" | sed -nE 's/.*node agent ([0-9]+\.[0-9]+\.[0-9]+).*/\1/p')"
    check_value "README.md: строка текущего релиза (node agent)" "$node_release" "$node_version"
  fi
fi

changelog="$ROOT_DIR/CHANGELOG.md"
if [[ ! -f "$changelog" ]]; then
  add_error "CHANGELOG.md: файл не найден"
else
  if ! grep -qE "^## \[${version_re}\] - " "$changelog"; then
    add_error "CHANGELOG.md: нет секции «## [$version] - дата»"
  fi
  if [[ "$allow_unreleased" != true || -n "$tag" ]] && grep -qE '^## \[Unreleased\]' "$changelog"; then
    add_error "CHANGELOG.md: осталась секция «## [Unreleased]» — переименуйте её в [$version]"
  fi
  # Панель (changelog_remote.py) знает только [Unreleased]: любой другой заголовок она примет за релиз.
  bad_heading="$(grep -m1 -E '^## \[[^0-9]' "$changelog" | grep -vE '^## \[Unreleased\]' || true)"
  if [[ -n "$bad_heading" ]]; then
    add_error "CHANGELOG.md: заголовок «$bad_heading» панель примет за релиз — нужен «## [Unreleased]» или «## [X.Y.Z] - дата»"
  fi
  nav="$(awk '
    /^## Быстрая навигация[[:space:]]*$/ { nav = 1; next }
    nav && /^## / { exit }
    nav { print }
  ' "$changelog")"
  if ! printf '%s\n' "$nav" | grep -qE "^[[:space:]]*-[[:space:]]*\[${version_re}\]\(#"; then
    add_error "CHANGELOG.md: нет пункта [$version](#...) в «Быстрая навигация»"
  fi
fi

if [[ -n "$tag" ]]; then
  tag_version="${tag#v}"
  if [[ "$tag_version" != "$version" ]]; then
    add_error "--tag: тег '$tag' (версия '$tag_version') не совпадает с frontend/package.json '$version'"
  fi
fi

if [[ "${#errors[@]}" -gt 0 ]]; then
  for error in "${errors[@]}"; do
    echo "ОШИБКА: $error" >&2
  done
  exit 1
fi

if [[ -n "$tag" ]]; then
  echo "Версии согласованы: панель $version, node agent $node_version, тег $tag"
else
  echo "Версии согласованы: панель $version, node agent $node_version"
fi
