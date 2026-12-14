#!/bin/sh
set -eu
# Ultra-fast (<5ms) bypass for Antigravity PreInvocation follow-up calls (invocationNum > 0)
if [ "${1:-}" = "pre-invocation" ] && [ "${2:-}" != "--platform" ]; then
  BODY=$(cat)
  case "$BODY" in
    *'"invocationNum":'[1-9]*|*'"invocationNum": '[1-9]*)
      printf '{}\n'
      exit 0
      ;;
  esac
  SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
  PLUGIN_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
  export PLUGIN_ROOT="${PLUGIN_ROOT:-$PLUGIN_DIR}"
  export PYTHONPATH="$PLUGIN_ROOT${PYTHONPATH:+:$PYTHONPATH}"
  # shellcheck source=scripts/_find_python.sh
  . "$SCRIPT_DIR/_find_python.sh"
  PY=$(find_anvil_python) || { printf '{}\n'; exit 0; }
  printf '%s' "$BODY" | "$PY" -u -m server.hook_engine "$@"
  exit $?
fi

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PLUGIN_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
export PLUGIN_ROOT="${PLUGIN_ROOT:-$PLUGIN_DIR}"
export PYTHONPATH="$PLUGIN_ROOT${PYTHONPATH:+:$PYTHONPATH}"

# shellcheck source=scripts/_find_python.sh
. "$SCRIPT_DIR/_find_python.sh"
PY=$(find_anvil_python) || { printf '{}\n'; exit 0; }
exec "$PY" -u -m server.hook_engine "$@"
