#!/usr/bin/env bash
# scripts/pr-guards.sh: секреты в добавленных строках и отчёт об ослаблении гейтов на временном репозитории.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

pass=0
fail=0
ok() {
  pass=$((pass + 1))
  echo "  OK  $1"
}
bad() {
  fail=$((fail + 1))
  echo "  FAIL $1" >&2
}
fail_now() {
  echo "  FAIL $*" >&2
  exit 1
}

unset GITHUB_STEP_SUMMARY

repo="$TMP/repo"
mkdir -p "$repo/backend" "$repo/frontend" "$repo/scripts"
git init -q -b main "$repo"
git -C "$repo" config user.email "test@example.com"
git -C "$repo" config user.name "Test"
git -C "$repo" config commit.gpgsign false
cp "$ROOT_DIR/scripts/pr-guards.sh" "$repo/scripts/pr-guards.sh"
chmod +x "$repo/scripts/pr-guards.sh"

printf 'line-length = 120\n' >"$repo/backend/ruff.toml"
printf 'skips: []\n' >"$repo/backend/bandit.yaml"
printf '{"compilerOptions":{"strict":true}}\n' >"$repo/frontend/tsconfig.json"
printf 'base\n' >"$repo/README.md"
git -C "$repo" add -A
git -C "$repo" commit -q -m "base"
base="$(git -C "$repo" rev-parse HEAD)"

commit_all() {
  git -C "$repo" add -A
  git -C "$repo" commit -q -m "$1"
}

reset_base() {
  git -C "$repo" reset -q --hard "$base"
}

run_guards() {
  local out="$1" status=0
  (cd "$repo" && bash scripts/pr-guards.sh "$base") >"$out" 2>&1 || status=$?
  return "$status"
}

echo "[test] чистый дифф проходит"
printf 'hello\n' >>"$repo/README.md"
commit_all "clean"
out="$TMP/clean.out"
status=0
run_guards "$out" || status=$?
if [[ "$status" -eq 0 ]] && ! grep -q 'SECRET' "$out"; then
  ok "clean diff exit 0"
else
  bad "clean diff: status=$status out=$(cat "$out")"
fi
reset_base

echo "[test] добавленный секрет валит проверку и значение не печатается"
sk_val="sk-""test1234567890"
gh_parts="gh""p_""abcdefghijklmnopqrstuvwx"
gh_token_val="$gh_parts"
pat_val="github""_pat_""abcdefghijklmnop"
aws_val="AKIA""0123456789ABCDEF"
pem_line="-----BEGIN ""RSA PRIVATE KEY-----"
{
  printf 'k1=%s\n' "$sk_val"
  printf 'k2=%s\n' "$gh_token_val"
  printf 'k3=%s\n' "$pat_val"
  printf 'k4=%s\n' "$aws_val"
} >"$repo/secrets.txt"
commit_all "secret"
out="$TMP/secret.out"
status=0
run_guards "$out" || status=$?
if [[ "$status" -eq 1 ]]; then
  ok "secret diff exit 1"
else
  bad "secret diff expected exit 1, got $status"
fi
for line_no in 1 2 3 4; do
  if grep -qF "secrets.txt:$line_no:" "$out"; then
    ok "secrets.txt:$line_no reported"
  else
    bad "secrets.txt:$line_no not reported"
  fi
done
for value in "$sk_val" "$gh_token_val" "$pat_val" "$aws_val"; do
  if [[ "$(cat "$out")" == *"$value"* ]]; then
    bad "secret value leaked into output"
  else
    ok "secret value hidden"
  fi
done
reset_base

echo "[test] голый заголовок ключа без тела не валит проверку"
printf 'header = "%s"\n' "$pem_line" >"$repo/bare-header.txt"
commit_all "bare header"
out="$TMP/bare-header.out"
status=0
run_guards "$out" || status=$?
if [[ "$status" -eq 0 ]] && ! grep -qF 'SECRET' "$out"; then
  ok "bare header passes"
else
  bad "bare header: status=$status out=$(cat "$out")"
fi
reset_base

echo "[test] заголовок ключа с телом из 64 base64-символов валит проверку"
pk_body64="$(printf 'QUFB%.0s' {1..16})"
[[ "${#pk_body64}" -eq 64 ]] || fail_now "pk_body64 length ${#pk_body64}"
{
  printf '%s\n' "$pem_line"
  printf '%s\n' "$pk_body64"
} >"$repo/pem-block.txt"
commit_all "private key block"
out="$TMP/pem-block.out"
status=0
run_guards "$out" || status=$?
if [[ "$status" -eq 1 ]] && grep -qF 'pem-block.txt:1:' "$out"; then
  ok "private key block exit 1 and header line reported"
else
  bad "private key block: status=$status out=$(cat "$out")"
fi
if [[ "$(cat "$out")" == *"$pk_body64"* || "$(cat "$out")" == *"$pem_line"* ]]; then
  bad "private key material leaked into output"
else
  ok "private key block values hidden"
fi
reset_base

echo "[test] ключ в одной строке с экранированным переводом строки валит проверку"
pk_inline64="$(printf 'WkJC%.0s' {1..16})"
[[ "${#pk_inline64}" -eq 64 ]] || fail_now "pk_inline64 length ${#pk_inline64}"
printf 'key = "%s\\n%s"\n' "$pem_line" "$pk_inline64" >"$repo/pem-inline.txt"
commit_all "inline private key"
out="$TMP/pem-inline.out"
status=0
run_guards "$out" || status=$?
if [[ "$status" -eq 1 ]] && grep -qF 'pem-inline.txt:1:' "$out"; then
  ok "inline private key exit 1 and line reported"
else
  bad "inline private key: status=$status out=$(cat "$out")"
fi
if [[ "$(cat "$out")" == *"$pk_inline64"* ]]; then
  bad "inline private key body leaked into output"
else
  ok "inline private key body hidden"
fi
reset_base

echo "[test] ослабленный ruff.toml попадает в отчёт без падения"
printf 'ignore = ["E501"]\n' >>"$repo/backend/ruff.toml"
commit_all "weakened ruff"
out="$TMP/ruff.out"
status=0
run_guards "$out" || status=$?
if [[ "$status" -eq 0 ]] && grep -qF 'backend/ruff.toml' "$out"; then
  ok "weakened ruff listed, exit 0"
else
  bad "weakened ruff: status=$status out=$(cat "$out")"
fi
reset_base

echo "[test] eslint без причины перечисляется, с причиной — нет"
directive="eslint-""disable"
printf '// %s-next-line no-console\n// %s-next-line no-console -- keep debug log\nconst x = 1\n' \
  "$directive" "$directive" >"$repo/frontend/foo.ts"
commit_all "eslint disable"
out="$TMP/eslint.out"
status=0
run_guards "$out" || status=$?
if [[ "$status" -eq 0 ]]; then
  ok "eslint-disable report exit 0"
else
  bad "eslint-disable report status=$status"
fi
if grep -qF 'frontend/foo.ts:1' "$out"; then
  ok "eslint-disable without reason listed"
else
  bad "eslint-disable without reason missing: $(cat "$out")"
fi
if grep -qF 'frontend/foo.ts:2' "$out"; then
  bad "eslint-disable with reason should not be listed"
else
  ok "eslint-disable with reason not listed"
fi

echo "[test] при GITHUB_STEP_SUMMARY отчёт пишется в файл, а не в stdout"
sum="$TMP/summary.md"
: >"$sum"
out="$TMP/eslint-summary.out"
status=0
if (cd "$repo" && GITHUB_STEP_SUMMARY="$sum" bash scripts/pr-guards.sh "$base") >"$out" 2>&1; then
  status=0
else
  status=$?
fi
if [[ "$status" -eq 0 ]] && grep -qF 'frontend/foo.ts:1' "$sum" && ! grep -qF 'frontend/foo.ts:1' "$out"; then
  ok "summary written to GITHUB_STEP_SUMMARY"
else
  bad "summary mode: status=$status stdout=$(cat "$out") summary=$(cat "$sum")"
fi
reset_base

echo
echo "Passed: $pass  Failed: $fail"
if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
