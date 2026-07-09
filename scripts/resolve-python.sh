_RESOLVE_ROOT="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
if [[ -x "$_RESOLVE_ROOT/.venv/bin/python3" ]]; then
  PYTHON="$_RESOLVE_ROOT/.venv/bin/python3"
else
  PYTHON="python3"
fi
export PYTHON
unset _RESOLVE_ROOT
