#!/usr/bin/env bash
# Общий выбор Python для backend/.venv (install.sh, systemd-exec-*.sh, апдейты).
# Не запускать напрямую — только source.
#
# Авто (пользователю ничего настраивать не нужно):
#   Ubuntu 24.04 → сначала 3.12 (есть в официальном apt), затем 3.13, 3.14
#   Ubuntu 26.04+ → сначала 3.14 (в apt только он), затем 3.13, 3.12
#   Debian 13 / прочие → сначала 3.13, затем 3.12, 3.14
#
# ADMINPANELAZ_OS_RELEASE — путь к os-release (для тестов; по умолчанию /etc/os-release).
#
# Опционально (только для отладки / особых сборок):
#   ADMINPANELAZ_PYTHON_PIN=1 ADMINPANELAZ_PYTHON_MINOR=12  — только эта ветка
#   ADMINPANELAZ_PYTHON_BIN=/path/to/python                 — явный интерпретатор

# shellcheck source=scripts/system-packages.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/system-packages.sh"

ADMINPANELAZ_PYTHON_MAJOR="${ADMINPANELAZ_PYTHON_MAJOR:-3}"

# Порядок minor: первой идёт ветка из официального apt этой ОС. Не путать с PIN — список
# всегда полный (3.12/3.13/3.14), пока PIN!=1: существующий venv на любой из них сохраняется.
_ap_python_auto_minor_order() {
  local os_release="${ADMINPANELAZ_OS_RELEASE:-/etc/os-release}"
  local id="" version_id="" major
  if [[ -r "$os_release" ]]; then
    # shellcheck disable=SC1090
    id="$(. "$os_release" && printf '%s' "${ID:-}")"
    # shellcheck disable=SC1090
    version_id="$(. "$os_release" && printf '%s' "${VERSION_ID:-}")"
  fi
  major="${version_id%%.*}"
  if [[ "$id" == "ubuntu" && "$major" =~ ^[0-9]+$ ]]; then
    # Ubuntu 24.x: python3.13 нет в официальном репозитории
    if (( major <= 24 )); then
      printf '%s\n' 12 13 14
      return
    fi
    # Ubuntu 26.04+: в apt только python3.14
    if (( major >= 26 )); then
      printf '%s\n' 14 13 12
      return
    fi
  fi
  printf '%s\n' 13 12 14
}

# Список "3.12" / "3.13" / "3.14" по приоритету. Устойчив к повторному source.
ap_python_candidate_versions() {
  local major="${ADMINPANELAZ_PYTHON_MAJOR:-3}"
  local m
  if [[ "${ADMINPANELAZ_PYTHON_PIN:-0}" == "1" && -n "${ADMINPANELAZ_PYTHON_MINOR:-}" ]]; then
    printf '%s\n' "${major}.${ADMINPANELAZ_PYTHON_MINOR}"
    return 0
  fi
  while IFS= read -r m; do
    [[ -n "$m" ]] || continue
    printf '%s\n' "${major}.${m}"
  done < <(_ap_python_auto_minor_order)
}

# Текущая «активная» ветка для логов (после resolve/apt). Дефолт — первый кандидат.
# sed дочитывает весь список; head закрывает канал после первой строки,
# из-за чего при pipefail source может завершиться с SIGPIPE.
ADMINPANELAZ_PYTHON_VERSION="$(ap_python_candidate_versions | sed -n '1p')"
ADMINPANELAZ_PYTHON_MINOR="${ADMINPANELAZ_PYTHON_VERSION#*.}"

_ap_python_die() {
  if declare -F die >/dev/null 2>&1; then
    die "$@"
  fi
  echo "[python] ОШИБКА: $*" >&2
  exit 1
}

_ap_python_log() {
  if declare -F log >/dev/null 2>&1; then
    log "$@"
    return
  fi
  echo "[python] $*"
}

_ap_python_warn() {
  if declare -F warn >/dev/null 2>&1; then
    warn "$@"
    return
  fi
  echo "[python] ВНИМАНИЕ: $*" >&2
}

_ap_python_install_hint() {
  local want
  want="$(ap_python_candidate_versions | paste -sd '/' -)"
  printf 'Нужен Python %s.x. Ubuntu 24.04: apt-get install -y python3.12 python3.12-venv python3.12-dev; Ubuntu 26.04: apt-get install -y python3.14 python3.14-venv python3.14-dev; Debian 13: apt-get install -y python3.13 python3.13-venv python3.13-dev' "$want"
}

# Версия интерпретатора: "3.13.5" или пусто при ошибке.
ap_python_report_version() {
  local bin="${1:-}"
  [[ -n "$bin" && -x "$bin" ]] || return 1
  "$bin" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null
}

# major.minor из полной версии ("3.13.5" → "3.13").
ap_python_mm() {
  local ver="${1:-}"
  [[ "$ver" =~ ^([0-9]+\.[0-9]+) ]] && printf '%s\n' "${BASH_REMATCH[1]}"
}

# true, если major.minor совпадает с целевой веткой ($2 или ADMINPANELAZ_PYTHON_VERSION).
ap_python_version_matches() {
  local ver="${1:-}"
  local want="${2:-$ADMINPANELAZ_PYTHON_VERSION}"
  [[ "$ver" == "${want}."* ]] || [[ "$ver" == "$want" ]]
}

# true, если версия входит в список кандидатов (3.12, 3.13 или 3.14).
ap_python_version_allowed() {
  local ver="${1:-}"
  local mm cand
  mm="$(ap_python_mm "$ver" || true)"
  [[ -n "$mm" ]] || return 1
  while IFS= read -r cand; do
    [[ "$mm" == "$cand" ]] && return 0
  done < <(ap_python_candidate_versions)
  return 1
}

# Зафиксировать выбранную ветку (после resolve / apt) — только для логов/сообщений.
# Не влияет на список кандидатов (повторный source не «запинит» ветку).
ap_python_set_active_version() {
  local mm="${1:-}"
  [[ -n "$mm" ]] || return 1
  ADMINPANELAZ_PYTHON_VERSION="$mm"
  ADMINPANELAZ_PYTHON_MAJOR="${mm%%.*}"
  ADMINPANELAZ_PYTHON_MINOR="${mm#*.}"
}

# Путь к python3.12 / python3.13 / python3.14 (или совместимому python3). Печатает путь в stdout.
ap_resolve_python() {
  local candidates=()
  local override="${ADMINPANELAZ_PYTHON_BIN:-}"
  local bin ver mm cand
  local tried=()

  if [[ -n "$override" ]]; then
    candidates+=("$override")
  fi

  while IFS= read -r cand; do
    candidates+=("python${cand}" "/usr/bin/python${cand}")
  done < <(ap_python_candidate_versions)

  for bin in "${candidates[@]}"; do
    [[ " ${tried[*]} " == *" $bin "* ]] && continue
    tried+=("$bin")
    if command -v "$bin" >/dev/null 2>&1; then
      bin="$(command -v "$bin")"
    elif [[ ! -x "$bin" ]]; then
      continue
    fi
    ver="$(ap_python_report_version "$bin" || true)"
    if ap_python_version_allowed "$ver"; then
      mm="$(ap_python_mm "$ver")"
      ap_python_set_active_version "$mm"
      printf '%s\n' "$bin"
      return 0
    fi
  done

  # Системный python3 — только если ветка из списка кандидатов
  if command -v python3 >/dev/null 2>&1; then
    bin="$(command -v python3)"
    ver="$(ap_python_report_version "$bin" || true)"
    if ap_python_version_allowed "$ver"; then
      mm="$(ap_python_mm "$ver")"
      ap_python_set_active_version "$mm"
      printf '%s\n' "$bin"
      return 0
    fi
  fi
  return 1
}

ap_require_python() {
  local bin ver
  if ! bin="$(ap_resolve_python)"; then
    _ap_python_die "$(_ap_python_install_hint)"
  fi
  ver="$(ap_python_report_version "$bin")"
  if ! ap_python_version_allowed "$ver"; then
    _ap_python_die "$(_ap_python_install_hint) (сейчас: $bin ($ver))"
  fi
  printf '%s\n' "$bin"
}

# Версия python внутри существующего venv (bin/python).
ap_venv_report_version() {
  local venv_dir="${1:-}"
  local py="${venv_dir}/bin/python"
  ap_python_report_version "$py"
}

# Пакеты apt для одной ветки: python3.12 python3.12-venv python3.12-dev
ap_python_apt_packages_for() {
  local mm="${1:-}"
  printf 'python%s python%s-venv python%s-dev\n' "$mm" "$mm" "$mm"
}

# Установить python через apt по порядку кандидатов (Ubuntu 24.04: 3.12 первым, 26.04: 3.14).
# Возвращает 0 и печатает выбранный mm в stdout при успехе.
ap_apt_install_python() {
  local cand pkgs
  while IFS= read -r cand; do
    if ! apt-cache show "python${cand}" >/dev/null 2>&1; then
      _ap_python_warn "Пакет python${cand} отсутствует в apt — пробуем следующую ветку"
      continue
    fi
    pkgs="$(ap_python_apt_packages_for "$cand")"
    # shellcheck disable=SC2086
    if ap_apt_get install -y $pkgs; then
      ap_python_set_active_version "$cand"
      printf '%s\n' "$cand"
      return 0
    fi
    _ap_python_warn "Пакеты Python ${cand} не установились — пробуем следующую ветку"
  done < <(ap_python_candidate_versions)
  return 1
}

# Создать/проверить venv. Существующий venv на любой разрешённой ветке (3.12/3.13/3.14)
# сохраняется — не гоняем Ubuntu на отсутствующую в её apt ветку. После апгрейда ОС
# (24.04 → 26.04) старый интерпретатор удалён, venv не запускается и пересоздаётся.
ap_ensure_venv() {
  local venv_dir="${1:-}"
  local py bin ver mm
  [[ -n "$venv_dir" ]] || _ap_python_die "ap_ensure_venv: не указан каталог venv"

  # -L: после обновления ОС bin/python — ссылка в никуда, и новый venv поверх неё не заработает.
  if [[ -x "${venv_dir}/bin/python" || -L "${venv_dir}/bin/python" ]]; then
    ver="$(ap_venv_report_version "$venv_dir" || true)"
    # Без pip окружение недоделано: его создание оборвали.
    if ap_python_version_allowed "$ver" && [[ -x "${venv_dir}/bin/pip" ]]; then
      mm="$(ap_python_mm "$ver")"
      ap_python_set_active_version "$mm"
      _ap_python_log "venv OK: ${venv_dir} (Python ${ver})"
      return 0
    fi
    _ap_python_warn "venv на Python ${ver:-unknown} не подходит — пересоздаём (${venv_dir})"
    rm -rf "$venv_dir"
  fi

  bin="$(ap_require_python)"
  # ap_require_python работает в подоболочке: выбранная там ветка сюда не доходит, берём её из файла.
  mm="$(ap_python_mm "$(ap_python_report_version "$bin")")"
  ap_python_set_active_version "$mm"

  _ap_python_log "Создание venv: $venv_dir (интерпретатор $bin, Python ${mm})"
  if ! "$bin" -m venv "$venv_dir"; then
    # Без пакета pythonX.Y-venv остаётся каталог с python, но без pip — он выглядел бы рабочим.
    rm -rf "$venv_dir"
    _ap_python_die "Не удалось создать окружение Python ${mm}: нужен пакет python${mm}-venv"
  fi
  py="${venv_dir}/bin/python"
  ver="$(ap_python_report_version "$py" || true)"
  if ! ap_python_version_matches "$ver" "$mm"; then
    _ap_python_die "После создания venv ожидался Python ${mm}.x, получено: ${ver:-unknown}"
  fi
}
