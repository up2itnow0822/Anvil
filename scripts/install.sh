#!/bin/sh
# Anvil 1-command universal installer, upgrader, uninstaller, and doctor.
# Usage: ./scripts/install.sh [--install|--upgrade|--uninstall|--check|--doctor] [--target antigravity|workspace|claude|cursor|codex] [--purge-data]
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
SRC_DIR=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
PLUGIN_NAME="anvil"

# shellcheck source=scripts/_find_python.sh
. "$SCRIPT_DIR/_find_python.sh"

ACTION=""
TARGET="antigravity"
PURGE_DATA=0
RUN_DOCTOR=0

while [ $# -gt 0 ]; do
  case "$1" in
    --install) ACTION="install" ;;
    --upgrade) ACTION="upgrade" ;;
    --uninstall) ACTION="uninstall" ;;
    --check) ACTION="check" ;;
    --doctor) RUN_DOCTOR=1 ;;
    --doctor-only) ACTION="doctor" ;;
    --purge-data) PURGE_DATA=1 ;;
    --target)
      shift
      [ $# -gt 0 ] || { echo "anvil install: --target requires a value" >&2; exit 2; }
      TARGET="$1"
      ;;
    -h|--help)
      cat <<'EOF'
Usage: ./scripts/install.sh [OPTIONS]
  --install           Install Anvil (default)
  --upgrade           Atomically upgrade in place + refresh running Antigravity MCP
  --uninstall         Remove installed plugin (keeps data unless --purge-data)
  --check             Compare installed version vs source (0=same, 10=update available, 2=missing)
  --doctor            Also run doctor after install/upgrade
  --doctor-only       Run diagnostics only
  --purge-data        Remove persistent SQLite data on --uninstall
  --target <name>     antigravity (default) | workspace | claude | cursor | codex
EOF
      exit 0
      ;;
    *)
      echo "anvil install: unknown argument: $1" >&2
      exit 2
      ;;
  esac
  shift
done

if [ -z "$ACTION" ]; then
  if [ "$RUN_DOCTOR" -eq 1 ]; then
    ACTION="doctor"
  else
    ACTION="install"
  fi
fi

PY=$(find_anvil_python) || { echo "anvil install: Python 3.9+ is required" >&2; exit 1; }

read_version() {
  manifest="$1"
  [ -f "$manifest" ] || { printf ''; return 0; }
  "$PY" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("version",""))' "$manifest" 2>/dev/null || true
}

SRC_VER=$(read_version "$SRC_DIR/.antigravity-plugin/plugin.json")

case "$TARGET" in
  antigravity)
    DEST_DIR="$HOME/.gemini/config/plugins/$PLUGIN_NAME"
    DATA_DIR="${ANVIL_DATA_DIR:-$HOME/.gemini/antigravity/plugin_data/$PLUGIN_NAME}"
    ;;
  workspace)
    DEST_DIR="$(pwd)/.agents/plugins/$PLUGIN_NAME"
    DATA_DIR="${ANVIL_DATA_DIR:-$HOME/.local/share/$PLUGIN_NAME}"
    ;;
  claude)
    DEST_DIR="$HOME/.claude/plugins/local/$PLUGIN_NAME"
    DATA_DIR="${ANVIL_DATA_DIR:-$HOME/.claude/plugin_data/$PLUGIN_NAME}"
    ;;
  cursor)
    DEST_DIR="$HOME/.cursor/plugins/$PLUGIN_NAME"
    DATA_DIR="${ANVIL_DATA_DIR:-$HOME/.cursor/plugin_data/$PLUGIN_NAME}"
    ;;
  codex)
    DEST_DIR="$HOME/.agents/plugins/$PLUGIN_NAME"
    DATA_DIR="${ANVIL_DATA_DIR:-$HOME/.local/share/$PLUGIN_NAME}"
    ;;
  *)
    echo "anvil install: unsupported target '$TARGET'" >&2
    exit 2
    ;;
esac

copy_bundle() {
  target_parent=$(dirname "$DEST_DIR")
  mkdir -p "$target_parent" "$DATA_DIR"
  staging="$target_parent/.${PLUGIN_NAME}.staging.$$"
  backup="$target_parent/.${PLUGIN_NAME}.bak.$$"
  rm -rf "$staging" "$backup"
  mkdir -p "$staging"

  # Copy clean plugin files (exclude .git, caches, temp UAT artifacts)
  (
    cd "$SRC_DIR"
    tar --exclude='.git' \
        --exclude='__pycache__' \
        --exclude='.pytest_cache' \
        --exclude='.ruff_cache' \
        --exclude='*.pyc' \
        --exclude='uat' \
        -cf - .
  ) | (cd "$staging" && tar -xf -)

  chmod 0755 \
    "$staging/bin/anvil" \
    "$staging/scripts/_find_python.sh" \
    "$staging/scripts/run-mcp.sh" \
    "$staging/scripts/run-hook.sh" \
    "$staging/scripts/run-cli.sh" \
    "$staging/scripts/install.sh"

  # Atomic swap preserving rollback on failure
  if [ -d "$DEST_DIR" ]; then
    mv "$DEST_DIR" "$backup"
  fi
  if mv "$staging" "$DEST_DIR"; then
    rm -rf "$backup"
  else
    [ -d "$backup" ] && mv "$backup" "$DEST_DIR"
    rm -rf "$staging"
    echo "anvil install: atomic swap failed" >&2
    exit 1
  fi

  # Pin discovered Python runtime for O(1) minimal-PATH startup
  printf '%s\n' "$PY" > "$DATA_DIR/python_path"
  "$PY" -c '
import json, sys, time
meta = {
    "name": "anvil",
    "version": sys.argv[1],
    "target": sys.argv[2],
    "install_dir": sys.argv[3],
    "source_dir": sys.argv[4],
    "python": sys.argv[5],
    "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
}
open(sys.argv[6], "w", encoding="utf-8").write(json.dumps(meta, indent=2) + "\n")
' "$SRC_VER" "$TARGET" "$DEST_DIR" "$SRC_DIR" "$PY" "$DATA_DIR/.install-meta.json"
}

refresh_antigravity_mcp() {
  if [ "$TARGET" != "antigravity" ] || [ -z "${ANTIGRAVITY_CSRF_TOKEN:-}" ]; then
    return 0
  fi
  ls_addr="${ANTIGRAVITY_LS_ADDRESS:-localhost:5387}"
  curl -sf -X POST \
    -H "Content-Type: application/json" \
    -H "x-codeium-csrf-token: ${ANTIGRAVITY_CSRF_TOKEN}" \
    -d '{"serverName":"anvil_core"}' \
    "http://${ls_addr}/exa.language_server_pb.LanguageServerService/RefreshMcpServers" >/dev/null 2>&1 || true
}

link_cli_bin() {
  [ "$TARGET" = "antigravity" ] || return 0
  bin_dir="$HOME/.local/bin"
  mkdir -p "$bin_dir" 2>/dev/null || return 0
  ln -sf "$DEST_DIR/bin/anvil" "$bin_dir/anvil" 2>/dev/null || true
}

unlink_cli_bin() {
  [ "$TARGET" = "antigravity" ] || return 0
  link_path="$HOME/.local/bin/anvil"
  if [ -L "$link_path" ]; then
    target_path=$(readlink "$link_path" 2>/dev/null || true)
    case "$target_path" in
      *"/anvil/bin/anvil") rm -f "$link_path" ;;
    esac
  fi
}

install_codex_bridge() {
  skills_dst="$HOME/.agents/skills"
  mkdir -p "$skills_dst"
  for sdir in "$DEST_DIR"/skills/*; do
    [ -d "$sdir" ] || continue
    sname=$(basename "$sdir")
    rm -rf "${skills_dst:?}/${sname:?}"
    cp -R "$sdir" "$skills_dst/$sname"
  done
}

case "$ACTION" in
  check)
    if [ ! -d "$DEST_DIR" ]; then
      echo "anvil ($TARGET): not installed (available: $SRC_VER)"
      exit 2
    fi
    INST_VER=$(read_version "$DEST_DIR/.antigravity-plugin/plugin.json")
    if [ "$INST_VER" = "$SRC_VER" ]; then
      echo "anvil ($TARGET): up-to-date ($INST_VER)"
      exit 0
    fi
    echo "anvil ($TARGET): update available ($INST_VER -> $SRC_VER)"
    exit 10
    ;;
  doctor)
    if [ -x "$DEST_DIR/scripts/run-cli.sh" ]; then
      PLUGIN_ROOT="$DEST_DIR" PLUGIN_DATA="$DATA_DIR" "$DEST_DIR/scripts/run-cli.sh" doctor --cwd "$DEST_DIR" --data-dir "$DATA_DIR"
    else
      PLUGIN_ROOT="$SRC_DIR" PLUGIN_DATA="$DATA_DIR" "$SRC_DIR/scripts/run-cli.sh" doctor --cwd "$SRC_DIR" --data-dir "$DATA_DIR"
    fi
    exit $?
    ;;
  uninstall)
    unlink_cli_bin
    if [ -d "$DEST_DIR" ]; then
      rm -rf "$DEST_DIR"
      echo "anvil ($TARGET): removed $DEST_DIR"
    else
      echo "anvil ($TARGET): not installed at $DEST_DIR"
    fi
    if [ "$PURGE_DATA" -eq 1 ] && [ -d "$DATA_DIR" ]; then
      rm -rf "$DATA_DIR"
      echo "anvil ($TARGET): purged data at $DATA_DIR"
    fi
    exit 0
    ;;
  install|upgrade)
    OLD_VER=$(read_version "$DEST_DIR/.antigravity-plugin/plugin.json")
    copy_bundle
    link_cli_bin
    if [ "$TARGET" = "codex" ]; then
      install_codex_bridge
    fi
    refresh_antigravity_mcp
    if [ -n "$OLD_VER" ]; then
      echo "anvil ($TARGET): upgraded $OLD_VER -> $SRC_VER at $DEST_DIR"
    else
      echo "anvil ($TARGET): installed $SRC_VER at $DEST_DIR"
    fi
    if [ "$RUN_DOCTOR" -eq 1 ]; then
      PLUGIN_ROOT="$DEST_DIR" PLUGIN_DATA="$DATA_DIR" "$DEST_DIR/scripts/run-cli.sh" doctor --cwd "$DEST_DIR" --data-dir "$DATA_DIR"
    fi
    ;;
esac
