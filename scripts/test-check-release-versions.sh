#!/usr/bin/env bash
# Проверка scripts/check-release-versions.sh и scripts/changelog-section.sh на временных деревьях.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CHECK="$ROOT_DIR/scripts/check-release-versions.sh"
SECTION="$ROOT_DIR/scripts/changelog-section.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TREE="$TMP/tree"

pass=0
fail=0
ok() { pass=$((pass + 1)); echo "  OK  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL $1" >&2; }

make_tree() {
  rm -rf "${TREE:?}"
  mkdir -p "$TREE/frontend" "$TREE/backend/app/services"
  cat >"$TREE/frontend/package.json" <<'EOF'
{
  "name": "adminpanel-az-frontend",
  "private": true,
  "version": "9.9.9",
  "type": "module"
}
EOF
  cat >"$TREE/frontend/package-lock.json" <<'EOF'
{
  "name": "adminpanel-az-frontend",
  "version": "9.9.9",
  "lockfileVersion": 3,
  "requires": true,
  "packages": {
    "": {
      "name": "adminpanel-az-frontend",
      "version": "9.9.9",
      "dependencies": {
        "x": "^1.0.0"
      }
    },
    "node_modules/x": {
      "version": "1.0.0"
    }
  }
}
EOF
  cat >"$TREE/README.md" <<'EOF'
# Panel

[![Version](https://img.shields.io/badge/Панель-9.9.9-blue?style=for-the-badge)](CHANGELOG.md)
[![Node agent](https://img.shields.io/badge/Node_agent-4.5.6-555?style=for-the-badge)](CHANGELOG.md)

Обновите агент, чтобы в «Узлах» отображалась версия **4.5.6**.

- **Node agent** — **4.5.6** (для HA: ≥ 1.3.0)

**Текущая версия: панель 9.9.9 · node agent 4.5.6** (2026-12-15)

> **В 9.9.9:** новое — node agent 4.5.6 — [CHANGELOG 9.9.9](CHANGELOG.md#999---2026-12-15)

> **В 9.8.0:** старое — node agent 4.4.0 — [CHANGELOG 9.8.0](CHANGELOG.md#980---2026-12-01)
EOF
  cat >"$TREE/CHANGELOG.md" <<'EOF'
# Changelog

## Быстрая навигация

- [9.9.9](#999---2026-12-15) — 2026-12-15
- [9.8.0](#980---2026-12-01) — 2026-12-01

---

## [9.9.9] - 2026-12-15

### Added

- Новое.

## [9.8.0] - 2026-12-01

- Старое.
EOF
  cat >"$TREE/backend/app/services/node_health.py" <<'EOF'
NODE_AGENT_VERSION = "4.5.6"
EOF
}

run_check() {
  status=0
  out="$(ROOT_DIR="$TREE" bash "$CHECK" "$@" 2>&1)" || status=$?
}

run_section() {
  status=0
  out="$(ROOT_DIR="$TREE" bash "$SECTION" "$@" 2>&1)" || status=$?
}

echo "[test] согласованное дерево проходит, в том числе с --tag"
make_tree
run_check
if [[ "$status" -eq 0 ]]; then ok "без тега"; else bad "без тега: код $status: $out"; fi
run_check --tag v9.9.9
if [[ "$status" -eq 0 ]]; then ok "с тегом"; else bad "с тегом: код $status: $out"; fi

echo "[test] расхождение version в package-lock.json"
make_tree
sed -i 's/^  "version": "9.9.9",/  "version": "9.9.8",/' "$TREE/frontend/package-lock.json"
run_check
if [[ "$status" -ne 0 ]] && grep -qF "package-lock.json" <<<"$out" && grep -qF "9.9.8" <<<"$out"; then
  ok "верхнеуровневый version"
else
  bad "верхнеуровневый version: код $status: $out"
fi

echo "[test] расхождение packages[\"\"].version в package-lock.json"
make_tree
sed -i 's/^      "version": "9.9.9",/      "version": "9.9.8",/' "$TREE/frontend/package-lock.json"
run_check
if [[ "$status" -ne 0 ]] && grep -qF 'packages[""].version' <<<"$out"; then
  ok "packages[\"\"].version"
else
  bad "packages[\"\"].version: код $status: $out"
fi

echo "[test] расхождение бейджа панели в README.md"
make_tree
sed -i 's/Панель-9.9.9/Панель-9.9.8/' "$TREE/README.md"
run_check
if [[ "$status" -ne 0 ]] && grep -qF "бейдж панели" <<<"$out"; then
  ok "бейдж панели"
else
  bad "бейдж панели: код $status: $out"
fi

echo "[test] нет секции версии в CHANGELOG.md"
make_tree
sed -i '/^## \[9\.9\.9\] - /d' "$TREE/CHANGELOG.md"
run_check
if [[ "$status" -ne 0 ]] && grep -qF "нет секции" <<<"$out"; then
  ok "нет секции"
else
  bad "нет секции: код $status: $out"
fi

echo "[test] осталась секция Unreleased"
make_tree
sed -i '/^## \[9\.9\.9\]/i ## [Unreleased]\n' "$TREE/CHANGELOG.md"
run_check
if [[ "$status" -ne 0 ]] && grep -qF "Unreleased" <<<"$out"; then
  ok "Unreleased"
else
  bad "Unreleased: код $status: $out"
fi
run_check --allow-unreleased
if [[ "$status" -eq 0 ]]; then ok "обычный PR с Unreleased"; else bad "обычный PR с Unreleased: код $status: $out"; fi
run_check --allow-unreleased --tag v9.9.9
if [[ "$status" -ne 0 ]] && grep -qF "Unreleased" <<<"$out"; then
  ok "тег с Unreleased"
else
  bad "тег с Unreleased: код $status: $out"
fi

echo "[test] заголовок, который панель примет за релиз"
make_tree
sed -i '/^## \[9\.9\.9\]/i ## [Не выпущено]\n' "$TREE/CHANGELOG.md"
run_check --allow-unreleased
if [[ "$status" -ne 0 ]] && grep -qF "примет за релиз" <<<"$out"; then
  ok "чужой заголовок"
else
  bad "чужой заголовок: код $status: $out"
fi

echo "[test] нет пункта в «Быстрая навигация»"
make_tree
sed -i '/^- \[9\.9\.9\]/d' "$TREE/CHANGELOG.md"
run_check
if [[ "$status" -ne 0 ]] && grep -qF "Быстрая навигация" <<<"$out"; then
  ok "навигация"
else
  bad "навигация: код $status: $out"
fi

echo "[test] расхождение версии node agent"
make_tree
sed -i 's/NODE_AGENT_VERSION = "4.5.6"/NODE_AGENT_VERSION = "4.5.7"/' "$TREE/backend/app/services/node_health.py"
run_check
if [[ "$status" -ne 0 ]] && grep -qE "Node_agent|node agent" <<<"$out" && grep -qF "4.5.7" <<<"$out"; then
  ok "node agent"
else
  bad "node agent: код $status: $out"
fi

echo "[test] расхождение тега"
make_tree
run_check --tag v9.9.8
if [[ "$status" -ne 0 ]] && grep -qF -- "--tag" <<<"$out" && grep -qF "v9.9.8" <<<"$out"; then
  ok "тег"
else
  bad "тег: код $status: $out"
fi

echo "[test] все расхождения сообщаются сразу"
make_tree
sed -i 's/Панель-9.9.9/Панель-9.9.8/' "$TREE/README.md"
sed -i 's/^  "version": "9.9.9",/  "version": "9.9.8",/' "$TREE/frontend/package-lock.json"
sed -i '/^## \[9\.9\.9\]/i ## [Unreleased]\n' "$TREE/CHANGELOG.md"
run_check --tag v9.9.8
if [[ "$status" -ne 0 ]] \
  && grep -qF "бейдж панели" <<<"$out" \
  && grep -qF "package-lock.json" <<<"$out" \
  && grep -qF "Unreleased" <<<"$out" \
  && grep -qF -- "--tag" <<<"$out"; then
  ok "четыре расхождения в одном выводе"
else
  bad "не все расхождения: код $status: $out"
fi

echo "[test] changelog-section.sh печатает только нужную секцию"
make_tree
run_section v9.9.9
if [[ "$status" -eq 0 ]] && grep -qF "Новое." <<<"$out" \
  && ! grep -qF "Старое." <<<"$out" \
  && ! grep -qF "## [9.9.9]" <<<"$out"; then
  ok "секция с v"
else
  bad "секция с v: код $status: $out"
fi
run_section 9.9.9
if [[ "$status" -eq 0 ]] && grep -qF "Новое." <<<"$out"; then
  ok "секция без v"
else
  bad "секция без v: код $status: $out"
fi

echo "[test] changelog-section.sh: нет секции"
make_tree
run_section 9.9.7
if [[ "$status" -ne 0 ]] && grep -qF "ОШИБКА" <<<"$out" && grep -qF "нет секции" <<<"$out"; then
  ok "нет секции"
else
  bad "нет секции: код $status: $out"
fi

echo "[test] changelog-section.sh: пустая секция"
cat >"$TMP/empty-changelog.md" <<'EOF'
## [1.2.3] - 2026-01-01

## [1.2.2] - 2025-12-01

- Старое.
EOF
status=0
out="$(CHANGELOG_FILE="$TMP/empty-changelog.md" bash "$SECTION" 1.2.3 2>&1)" || status=$?
if [[ "$status" -ne 0 ]] && grep -qF "ОШИБКА" <<<"$out" && grep -qF "пуста" <<<"$out"; then
  ok "пустая секция"
else
  bad "пустая секция: код $status: $out"
fi

echo "[test] changelog-section.sh: CHANGELOG_FILE переопределяет путь"
cat >"$TMP/custom-changelog.md" <<'EOF'
## [1.2.3] - 2026-01-01

- Своё тело.

## [1.2.2] - 2025-12-01

- Старое.
EOF
status=0
out="$(CHANGELOG_FILE="$TMP/custom-changelog.md" bash "$SECTION" v1.2.3 2>&1)" || status=$?
if [[ "$status" -eq 0 ]] && grep -qF "Своё тело." <<<"$out" && ! grep -qF "Старое." <<<"$out"; then
  ok "CHANGELOG_FILE"
else
  bad "CHANGELOG_FILE: код $status: $out"
fi

echo
if [[ "$fail" -gt 0 ]]; then
  echo "Провалено проверок: $fail" >&2
  exit 1
fi
echo "Пройдено проверок: $pass"
