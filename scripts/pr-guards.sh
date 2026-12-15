#!/usr/bin/env bash
# Проверки диффа перед PR: секреты в добавленных строках (падение) и ослабление гейтов (только отчёт).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
BASE_REF="${1:-origin/main}"

if ! git -C "$ROOT_DIR" rev-parse --verify --quiet "${BASE_REF}^{commit}" >/dev/null; then
  echo "ОШИБКА: базовая ссылка не найдена: $BASE_REF" >&2
  exit 2
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
DIFF_FILE="$TMP_DIR/diff.txt"

if ! git -C "$ROOT_DIR" diff --no-color --no-ext-diff --unified=0 "$BASE_REF"...HEAD -- >"$DIFF_FILE"; then
  echo "ОШИБКА: не удалось получить git diff $BASE_REF...HEAD" >&2
  exit 2
fi

declare -a secret_findings=()
declare -a eslint_findings=()
declare -a gate_changed=()

sk_re='(^|[^A-Za-z0-9])sk-[A-Za-z0-9]'
pk_re='-----BEGIN [A-Z ]*PRIVATE KEY'
pk_inline_re='-----BEGIN [A-Z ]*PRIVATE KEY-----[[:space:]]*(\\r)?\\n[[:space:]]*[A-Za-z0-9+/=]{40,}'
pk_body_re='^[[:space:]]*[A-Za-z0-9+/=]{40,}[[:space:]]*$'
eslint_directive_re='(//|/\*)[[:space:]]*eslint-disable'
eslint_reason_re='eslint-disable.* -- [^[:space:]]'
hunk_re='^@@ -[0-9]+(,[0-9]+)? \+([0-9]+)(,[0-9]+)? @@'

check_added_line() {
  local file="$1" lineno="$2" content="$3"
  if [[ "$content" =~ $sk_re ]]; then
    secret_findings+=("$file:$lineno: pattern=openai-style-key")
  fi
  if [[ "$content" == *ghp''_* ]]; then
    secret_findings+=("$file:$lineno: pattern=ghp-token")
  fi
  if [[ "$content" == *github''_pat''_* ]]; then
    secret_findings+=("$file:$lineno: pattern=github_pat-token")
  fi
  if [[ "$content" =~ AKIA[0-9A-Z]{16} ]]; then
    secret_findings+=("$file:$lineno: pattern=aws-access-key")
  fi
  if [[ "$content" =~ $eslint_directive_re ]] && [[ ! "$content" =~ $eslint_reason_re ]]; then
    eslint_findings+=("$file:$lineno")
  fi
}

cur_file=""
new_line=0
in_hunk=0
pending_pk_line=""
while IFS= read -r line || [[ -n "$line" ]]; do
  if [[ "$line" == "diff --git "* ]]; then
    in_hunk=0
    cur_file=""
    pending_pk_line=""
    continue
  fi
  if [[ "$line" =~ $hunk_re ]]; then
    new_line="${BASH_REMATCH[2]}"
    in_hunk=1
    pending_pk_line=""
    continue
  fi
  if [[ "$in_hunk" -eq 0 ]]; then
    if [[ "$line" == "+++ b/"* ]]; then
      cur_file="${line#+++ b/}"
    fi
    continue
  fi
  case "$line" in
    +*)
      content="${line:1}"
      if [[ -n "$pending_pk_line" ]]; then
        if [[ "$content" =~ $pk_body_re ]]; then
          secret_findings+=("$cur_file:$pending_pk_line: pattern=private-key-block")
          pending_pk_line=""
        elif [[ ! "$content" =~ $pk_re ]]; then
          pending_pk_line=""
        fi
      fi
      if [[ "$content" =~ $pk_re ]]; then
        if [[ "$content" =~ $pk_inline_re ]]; then
          secret_findings+=("$cur_file:$new_line: pattern=private-key-block")
        else
          pending_pk_line="$new_line"
        fi
      fi
      check_added_line "$cur_file" "$new_line" "$content"
      new_line=$((new_line + 1))
      ;;
    " "*)
      new_line=$((new_line + 1))
      ;;
  esac
done <"$DIFF_FILE"

for gate in backend/ruff.toml backend/bandit.yaml frontend/tsconfig.json; do
  changed="$(git -C "$ROOT_DIR" diff --name-only "$BASE_REF"...HEAD -- "$gate")"
  if [[ -n "$changed" ]]; then
    gate_changed+=("$gate")
  fi
done

if [[ "${#secret_findings[@]}" -gt 0 ]]; then
  echo "Найдены секреты в добавленных строках (значения скрыты):"
  for finding in "${secret_findings[@]}"; do
    echo "  SECRET $finding"
  done
fi

print_gate_report() {
  local gate finding
  echo "## Проверка ослабления гейтов"
  echo
  if [[ "${#gate_changed[@]}" -eq 0 && "${#eslint_findings[@]}" -eq 0 ]]; then
    echo "Ослаблений гейтов не найдено."
    return
  fi
  for gate in "${gate_changed[@]}"; do
    echo "- \`$gate\`: файл гейта изменён — проверьте ослабление правил"
  done
  for finding in "${eslint_findings[@]}"; do
    echo "- \`$finding\`: \`eslint-disable\` без причины \`-- reason\`"
  done
}

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  print_gate_report >>"$GITHUB_STEP_SUMMARY"
  echo >>"$GITHUB_STEP_SUMMARY"
else
  print_gate_report
fi

if [[ "${#secret_findings[@]}" -gt 0 ]]; then
  exit 1
fi
