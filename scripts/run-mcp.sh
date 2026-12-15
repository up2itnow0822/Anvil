#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PLUGIN_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
export PLUGIN_ROOT="$PLUGIN_DIR"

# shellcheck source=scripts/_find_python.sh
. "$SCRIPT_DIR/_find_python.sh"
PY=$(find_anvil_python) || { echo '{"error":"python3 not found"}' >&2; exit 1; }
exec_anvil_module "$PY" "$PLUGIN_ROOT" server.mcp_server "$@"
