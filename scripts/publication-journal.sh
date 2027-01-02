#!/usr/bin/env bash
# Журнал переживает оба setup, перезапуск панели и локальные commit nginx.
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export ENV_FILE="${ENV_FILE:-$ROOT_DIR/backend/.env}"
umask 077
exec python3 -I "$ROOT_DIR/scripts/publication_journal.py" "$@"
