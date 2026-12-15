#!/bin/sh
# Shared silent POSIX Python 3.9+ resolver for minimal-PATH hooks & MCP servers.
# NEVER source shell rc files (slow, and banners corrupt JSON-RPC / protojson stdout!).

find_anvil_python() {
  if [ -n "${ANVIL_PYTHON:-}" ] && [ -x "${ANVIL_PYTHON}" ]; then
    printf '%s\n' "$ANVIL_PYTHON"
    return 0
  fi
  if [ -n "${PLUGIN_DATA:-}" ] && [ -r "$PLUGIN_DATA/python_path" ]; then
    pinned=$(cat "$PLUGIN_DATA/python_path" 2>/dev/null || true)
    if [ -n "$pinned" ] && [ -x "$pinned" ]; then
      printf '%s\n' "$pinned"
      return 0
    fi
  fi
  for cand in \
    "$HOME/miniconda3/bin/python3" \
    "$HOME/miniforge3/bin/python3" \
    "$HOME/anaconda3/bin/python3" \
    "$HOME/.pyenv/shims/python3" \
    "$HOME/.local/bin/python3" \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3"
  do
    if [ -x "$cand" ]; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  if [ -x "/usr/bin/python3" ]; then
    printf '%s\n' "/usr/bin/python3"
    return 0
  fi
  return 1
}

# Load this bundle even when the caller's project has its own server package.
# Preserve the working directory for tools that default to the current project.
exec_anvil_module() {
  interpreter=$1
  shift
  exec "$interpreter" -I -B -u -c '
import runpy, sys
sys.path.insert(0, sys.argv.pop(1))
runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)
' "$@"
}
