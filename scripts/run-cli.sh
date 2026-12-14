#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PLUGIN_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
export PLUGIN_ROOT="${PLUGIN_ROOT:-$PLUGIN_DIR}"
export PYTHONPATH="$PLUGIN_ROOT${PYTHONPATH:+:$PYTHONPATH}"
if [ -z "${PLUGIN_DATA:-}" ] && [ -z "${ANVIL_DATA_DIR:-}" ]; then
  if [ -d "$HOME/.gemini/antigravity/plugin_data/anvil" ] || [ -d "$HOME/.gemini/config/plugins/anvil" ]; then
    export PLUGIN_DATA="$HOME/.gemini/antigravity/plugin_data/anvil"
  fi
fi

# shellcheck source=scripts/_find_python.sh
. "$SCRIPT_DIR/_find_python.sh"
PY=$(find_anvil_python) || { echo 'anvil: python3 (>=3.9) not found' >&2; exit 1; }
exec "$PY" -u -m server.cli "$@"
