#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

# shellcheck source=repo-env.sh
source "$SCRIPT_DIR/repo-env.sh"
# shellcheck source=resolve-python.sh
source "$SCRIPT_DIR/resolve-python.sh" "$ROOT_DIR"

: "${INTERNAL_PATTERN:=@fab-test/*}"

exec "$PYTHON" check.py \
  --server-id "$JF_SERVER_ID" \
  --virtual "$VIRTUAL_REPO" \
  --internal-pattern "$INTERNAL_PATTERN" \
  "$@"
