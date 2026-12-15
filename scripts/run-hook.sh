#!/bin/sh
set -eu
unset BODY
# Ultra-fast (<5ms) bypass for Antigravity PreInvocation follow-up calls (invocationNum > 0)
if [ "${1:-}" = "pre-invocation" ] && [ "${2:-}" != "--platform" ]; then
  BODY=$(cat)
  case "$BODY" in
    *'"invocationNum":'[1-9]*|*'"invocationNum": '[1-9]*)
      printf '{}\n'
      exit 0
      ;;
  esac
fi

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PLUGIN_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
export PLUGIN_ROOT="$PLUGIN_DIR"

# shellcheck source=scripts/_find_python.sh
. "$SCRIPT_DIR/_find_python.sh"
PY=$(find_anvil_python) || { printf '{}\n'; exit 0; }
if [ "${BODY+x}" = x ]; then
  printf '%s' "$BODY" | exec_anvil_module "$PY" "$PLUGIN_ROOT" server.hook_engine "$@"
else
  exec_anvil_module "$PY" "$PLUGIN_ROOT" server.hook_engine "$@"
fi
