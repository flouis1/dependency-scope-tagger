#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -d .venv ]]; then
  echo "Creating .venv..."
  python3 -m venv .venv
fi

echo "Upgrading pip..."
.venv/bin/python -m pip install --upgrade 'pip>=24.3'

echo "Installing dependencies..."
.venv/bin/pip install -r requirements-dev.txt

echo ""
echo "Setup complete."
echo "  source .venv/bin/activate"
echo "  export JF_SERVER_ID=psemea"
