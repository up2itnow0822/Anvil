#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PLUGIN_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
export PLUGIN_ROOT="${PLUGIN_ROOT:-$PLUGIN_DIR}"
export PYTHONPATH="$PLUGIN_ROOT${PYTHONPATH:+:$PYTHONPATH}"

# shellcheck source=scripts/_find_python.sh
. "$SCRIPT_DIR/_find_python.sh"
PY=$(find_anvil_python) || { echo '{"error":"python3 not found"}' >&2; exit 1; }
exec "$PY" -u -m server.mcp_server "$@"
