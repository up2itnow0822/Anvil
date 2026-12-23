#!/bin/sh
# Anvil 1-command universal installer, upgrader, uninstaller, and doctor.
# Usage: ./scripts/install.sh [--install|--upgrade|--uninstall|--check|--doctor-only] [--doctor] [--target antigravity|workspace|claude|cursor|codex] [--purge-data]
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
  --upgrade           Upgrade in place + refresh running Antigravity MCP
  --uninstall         Remove installed plugin (keeps data unless --purge-data)
  --check             Compare installed version vs source (0=same, 10=update available, 2=missing)
  --doctor            Validate the staged bundle before install/upgrade, or check the installed target alone
  --doctor-only       Check the installed target only (use ./bin/anvil doctor for this checkout)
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

run_bundle_doctor() {
  PLUGIN_ROOT="$1" PLUGIN_DATA="$2" "$1/scripts/run-cli.sh" doctor --cwd "$1" --data-dir "$2"
}

verify_bundle_doctor() {
  # A broken launcher may exit successfully without producing a doctor report.
  report=""
  code=1
  if [ -f "$1/scripts/run-cli.sh" ] && [ -x "$1/scripts/run-cli.sh" ]; then
    code=0
    report=$(run_bundle_doctor "$1" "$2") || code=$?
  fi
  printf '%s' "$report" | "$PY" -I -B -X utf8 "$SCRIPT_DIR/verify_doctor.py" "$TARGET" "$1" "$2" "$code"
}

clean_install_stage() {
  if [ -d "$backup" ]; then
    if [ -e "$DEST_DIR" ] || [ -L "$DEST_DIR" ]; then
      echo "anvil install: previous bundle retained at $backup" >&2
      return
    fi
    mv "$backup" "$DEST_DIR" || return
  fi
  rm -rf "$work_dir"
}

copy_bundle() {
  target_parent=$(dirname "$DEST_DIR")
  mkdir -p "$target_parent"
  work_dir=$(mktemp -d "$target_parent/.${PLUGIN_NAME}.install.XXXXXXXX")
  staging="$work_dir/$PLUGIN_NAME"
  backup="$work_dir/previous"
  trap clean_install_stage 0
  trap 'exit 1' HUP INT TERM
  mkdir "$staging"

  # Prune generated paths and workspace installs before archiving. Tar exclude patterns
  # can match a path suffix on some platforms, including nested dist directories.
  (
    cd "$SRC_DIR"
    find . \( -path './dist' -o -path './tests/analyzers/node_modules' \
        -o -name '.git' -o -path '*/.agents/plugins' -o -name '.anvil.install.*' \
        -o -name '__pycache__' -o -name '.pytest_cache' -o -name '.ruff_cache' \
        -o -name '*.pyc' -o -name 'uat' \) -prune -o -print0 > "$work_dir/bundle-files"
    tar -cf "$work_dir/bundle.tar" --null --no-recursion -T "$work_dir/bundle-files"
  )
  tar -xf "$work_dir/bundle.tar" -C "$staging"
  rm -f "$work_dir/bundle.tar"

  chmod 0755 \
    "$staging/bin/anvil" \
    "$staging/scripts/_find_python.sh" \
    "$staging/scripts/run-mcp.sh" \
    "$staging/scripts/run-hook.sh" \
    "$staging/scripts/run-cli.sh" \
    "$staging/scripts/install.sh"

  if [ "$RUN_DOCTOR" -eq 1 ]; then
    if [ -e "$DATA_DIR/state.sqlite" ]; then
      "$PY" -I -B - "$staging" "$DATA_DIR" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from server.engines.doctor import verify_retained_state
verify_retained_state(Path(sys.argv[2]))
PY
    fi
    validation_data="$work_dir/doctor-data"
    mkdir "$validation_data"
    printf '%s\n' "$PY" > "$validation_data/python_path"
    ANVIL_DATA_DIR="$validation_data" verify_bundle_doctor "$staging" "$validation_data"
  fi

  mkdir -p "$DATA_DIR"
  # Keep the previous bundle until the replacement has moved into place.
  if [ -d "$DEST_DIR" ]; then
    mv "$DEST_DIR" "$backup"
  fi
  if mv "$staging" "$DEST_DIR"; then
    if [ "$TARGET" = "codex" ]; then
      sync_codex_bridge "$backup"
    fi
    rm -rf "$backup"
  else
    echo "anvil install: bundle replacement failed" >&2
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
  clean_install_stage
  trap - 0 HUP INT TERM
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

is_installed_cli_link() {
  [ -L "$1" ] && [ "$(readlink "$1")" = "$DEST_DIR/bin/anvil" ]
}

link_cli_bin() {
  [ "$TARGET" = "antigravity" ] || return 0
  bin_dir="$HOME/.local/bin"
  link_path="$bin_dir/anvil"
  mkdir -p "$bin_dir" 2>/dev/null || return 0
  if is_installed_cli_link "$link_path"; then
    return 0
  fi
  if ! "$PY" -c 'import os, sys; os.symlink(sys.argv[1], sys.argv[2])' \
    "$DEST_DIR/bin/anvil" "$link_path" 2>/dev/null; then
    echo "anvil install: kept $link_path unchanged. Run $DEST_DIR/bin/anvil directly." >&2
  fi
}

unlink_cli_bin() {
  [ "$TARGET" = "antigravity" ] || return 0
  link_path="$HOME/.local/bin/anvil"
  if is_installed_cli_link "$link_path"; then
    rm -f "$link_path"
  fi
}

sync_codex_bridge() {
  "$PY" "$SRC_DIR/scripts/codex_bridge.py" "$DEST_DIR" "$1" "$DATA_DIR" "$ACTION"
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
    verify_bundle_doctor "$DEST_DIR" "$DATA_DIR"
    exit $?
    ;;
  uninstall)
    if [ "$TARGET" = "codex" ]; then
      sync_codex_bridge "$DEST_DIR"
    fi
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
    refresh_antigravity_mcp
    if [ -n "$OLD_VER" ]; then
      echo "anvil ($TARGET): upgraded $OLD_VER -> $SRC_VER at $DEST_DIR"
    else
      echo "anvil ($TARGET): installed $SRC_VER at $DEST_DIR"
    fi
    ;;
esac
