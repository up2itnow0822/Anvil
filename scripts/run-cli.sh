#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PLUGIN_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
export PLUGIN_ROOT="$PLUGIN_DIR"
if [ -z "${PLUGIN_DATA:-}${ANVIL_DATA_DIR:-}${CLAUDE_PLUGIN_DATA:-}" ]; then
  if [ "$PLUGIN_DIR" -ef "$HOME/.claude/plugins/local/anvil" ]; then
    export PLUGIN_DATA="$HOME/.claude/plugin_data/anvil"
  elif [ "$PLUGIN_DIR" -ef "$HOME/.cursor/plugins/anvil" ]; then
    export PLUGIN_DATA="$HOME/.cursor/plugin_data/anvil"
  elif [ -d "$HOME/.gemini/antigravity/plugin_data/anvil" ] || [ -d "$HOME/.gemini/config/plugins/anvil" ]; then
    export PLUGIN_DATA="$HOME/.gemini/antigravity/plugin_data/anvil"
  fi
fi

# shellcheck source=scripts/_find_python.sh
. "$SCRIPT_DIR/_find_python.sh"
PY=$(find_anvil_python) || { echo 'anvil: python3 (>=3.9) not found' >&2; exit 1; }
exec_anvil_module "$PY" "$PLUGIN_ROOT" server.cli "$@"
