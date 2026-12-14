#!/usr/bin/env python3
"""Build upload-ready plugin archives for Claude (Cowork/Code/Desktop) and ChatGPT/Codex."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from server import VERSION  # noqa: E402
from server.engines.version_sync import sync_versions  # noqa: E402
from server.mcp_server import TOOL_SPECS  # noqa: E402

SKIP_PARTS = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache", ".git", ".DS_Store", "dist"})
FIXED_ZIP_TIME = (2026, 12, 13, 0, 0, 0)
RELEASE_VERSION_FILES = {
    ".antigravity-plugin/plugin.json",
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    ".cursor-plugin/plugin.json",
    "server/__init__.py",
}


def _iter_tree(root: Path, rel_paths: Iterable[str]) -> List[Tuple[str, Path]]:
    collected: List[Tuple[str, Path]] = []
    for rel in rel_paths:
        target = root / rel
        if not target.exists():
            continue
        if target.is_file():
            collected.append((rel, target))
            continue
        for child in sorted(target.rglob("*")):
            if child.is_dir() or any(p in SKIP_PARTS for p in child.parts) or child.suffix in (".pyc", ".pyo"):
                continue
            collected.append((child.relative_to(root).as_posix(), child))
    return collected


def _write_zip_entry(zf: zipfile.ZipFile, arcname: str, data: bytes, mode: int = 0o644) -> None:
    info = zipfile.ZipInfo(arcname, date_time=FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3  # Unix permissions preserved
    info.external_attr = (stat.S_IFREG | mode) << 16
    zf.writestr(info, data)


def _add_files(zf: zipfile.ZipFile, root: Path, rel_paths: Iterable[str]) -> None:
    for arcname, src in _iter_tree(root, rel_paths):
        st_mode = stat.S_IMODE(os.stat(src).st_mode)
        mode = 0o755 if (st_mode & 0o111) else 0o644
        _write_zip_entry(zf, arcname, src.read_bytes(), mode=mode)


def _json_bytes(obj: Dict[str, Any]) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _mcpb_manifest() -> Dict[str, Any]:
    return {
        "manifest_version": "0.3",
        "name": "anvil",
        "display_name": "Anvil Engineering Toolbelt",
        "version": VERSION,
        "description": "Deterministic 8-tool engineering MCP server for code quality, OWASP security, UAT, ship preflight, marketing truth audits, and repo mapping.",
        "long_description": (
            "Pure Python 3.9+ stdlib MCP server exposing Anvil's 8 deterministic engineering tools "
            "(anvil_map, anvil_quality, anvil_security, anvil_uat, anvil_ship, anvil_market, anvil_state, anvil_doctor) "
            "with zero third-party packages and zero required API keys."
        ),
        "author": {"name": "Bill Wilson", "url": "https://github.com/up2itnow0822"},
        "repository": {"type": "git", "url": "https://github.com/up2itnow0822/Anvil"},
        "license": "Apache-2.0",
        "icon": "icon.png",
        "tools": [{"name": t["name"], "description": t["description"]} for t in TOOL_SPECS],
        "server": {
            "type": "python",
            "entry_point": "server/mcp_server.py",
            "mcp_config": {
                "command": "python3",
                "args": ["-u", "-m", "server.mcp_server"],
                "env": {
                    "PYTHONPATH": "${__dirname}",
                    "PLUGIN_ROOT": "${__dirname}",
                },
            },
        },
        "compatibility": {
            "platforms": ["darwin", "linux", "win32"],
            "runtimes": {"python": ">=3.9.0"},
        },
    }


def _openai_root_manifest(include_mcp: bool) -> Dict[str, Any]:
    manifest: Dict[str, Any] = {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        "name": "anvil",
        "version": VERSION,
        "description": (
            "Full-lifecycle engineering plugin covering Research, Plan, Build, Review, UAT, Ship, Market, and Maintain "
            "with deterministic Python stdlib quality, OWASP security, UAT, and release gates."
        ),
        "author": {"name": "Bill Wilson", "url": "https://github.com/up2itnow0822"},
        "license": "Apache-2.0",
        "skills": "./skills/",
        "extensions": {
            "com.openai": {
                "interface": {
                    "displayName": "Anvil Engineering Lifecycle",
                    "shortDescription": "7-stage engineering plugin with deterministic quality, security, UAT, and ship gates.",
                    "longDescription": (
                        "Unites adaptive Tiny/Standard/Full ceremony sizing, 11 progressive-disclosure lifecycle skills, "
                        "and pure Python 3.9+ stdlib deterministic analyzers for repo mapping, Boy-Scout diff-ratcheted quality, "
                        "OWASP/Agentic security, evidence-enforced UAT, clean-room shipping, and code-truth marketing audits."
                    ),
                    "developerName": "Bill Wilson",
                    "category": "Developer Tools",
                    "capabilities": ["Interactive"],
                    "defaultPrompt": "Use Anvil to plan, build, review, UAT-verify, and ship my next engineering task.",
                },
                "icons": {"light": "./assets/icon.png", "dark": "./assets/icon.png"},
            }
        },
    }
    if include_mcp:
        manifest["mcpServers"] = "./mcp.json"
    return manifest


def _codex_compat_manifest(include_mcp: bool) -> Dict[str, Any]:
    manifest: Dict[str, Any] = {
        "name": "anvil",
        "version": VERSION,
        "description": (
            "Full-lifecycle engineering plugin covering Research, Plan, Build, Review, UAT, Ship, Market, and Maintain "
            "with deterministic Python stdlib quality, OWASP security, and release gates."
        ),
        "author": {"name": "Bill Wilson"},
        "skills": "./skills/",
        "icons": {"light": "./assets/icon.png", "dark": "./assets/icon.png"},
    }
    if include_mcp:
        manifest["mcp"] = "./mcp.json"
        manifest["mcpServers"] = "./mcp.json"
    return manifest


def _codex_mcp_config() -> Dict[str, Any]:
    return {
        "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        "mcpServers": {
            "anvil": {
                "type": "stdio",
                "command": "sh",
                "args": ["./scripts/run-mcp.sh"],
            }
        }
    }


def _build_claude_plugin(root: Path, out_dir: Path) -> List[Path]:
    zip_path = out_dir / f"anvil-claude-plugin-v{VERSION}.zip"
    plugin_path = out_dir / f"anvil-claude-plugin-v{VERSION}.plugin"
    entries = [
        ".claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
        ".mcp.json",
        "hooks/hooks.json",
        "rules/AGENTS.md",
        "skills",
        "platform/claude/agents",
        "server",
        "bin/anvil",
        "scripts/_find_python.sh",
        "scripts/run-mcp.sh",
        "scripts/run-mcp-http.sh",
        "scripts/run-hook.sh",
        "scripts/run-cli.sh",
        "scripts/run-mcp.cmd",
        "scripts/run-hook.cmd",
        "scripts/run-cli.cmd",
        "scripts/run-python.cmd",
        "assets/logo.svg",
        "assets/icon.png",
        "README.md",
        "LICENSE",
        "CHANGELOG.md",
    ]
    with zipfile.ZipFile(zip_path, "w") as zf:
        _add_files(zf, root, entries)
    shutil.copyfile(zip_path, plugin_path)
    return [plugin_path, zip_path]


def _build_claude_mcpb(root: Path, out_dir: Path) -> Path:
    mcpb_path = out_dir / f"anvil-claude-desktop-v{VERSION}.mcpb"
    entries = [
        "server",
        "bin/anvil",
        "scripts/_find_python.sh",
        "scripts/run-mcp.sh",
        "scripts/run-mcp-http.sh",
        "scripts/run-cli.sh",
        "assets/logo.svg",
        "README.md",
        "LICENSE",
        "CHANGELOG.md",
    ]
    with zipfile.ZipFile(mcpb_path, "w") as zf:
        _write_zip_entry(zf, "manifest.json", _json_bytes(_mcpb_manifest()))
        icon_src = root / "assets" / "icon.png"
        if icon_src.is_file():
            _write_zip_entry(zf, "icon.png", icon_src.read_bytes())
        _add_files(zf, root, entries)
    return mcpb_path


def _build_chatgpt_bundle(root: Path, out_dir: Path, include_mcp: bool) -> Path:
    suffix = "codex-mcp-plugin" if include_mcp else "chatgpt-plugin"
    out_path = out_dir / f"anvil-{suffix}-v{VERSION}.zip"
    entries = [
        "rules/AGENTS.md",
        "skills",
        "server",
        "bin/anvil",
        "scripts/_find_python.sh",
        "scripts/run-cli.sh",
        "assets/logo.svg",
        "assets/icon.png",
        "README.md",
        "LICENSE",
        "CHANGELOG.md",
    ]
    if include_mcp:
        entries.extend([
            "scripts/run-mcp.sh",
            "scripts/run-mcp-http.sh",
            "scripts/run-mcp.cmd",
            "scripts/run-python.cmd",
            "scripts/run-cli.cmd",
        ])
    with zipfile.ZipFile(out_path, "w") as zf:
        _write_zip_entry(zf, "plugin.json", _json_bytes(_openai_root_manifest(include_mcp)))
        _write_zip_entry(zf, ".codex-plugin/plugin.json", _json_bytes(_codex_compat_manifest(include_mcp)))
        if include_mcp:
            _write_zip_entry(zf, "mcp.json", _json_bytes(_codex_mcp_config()))
        _add_files(zf, root, entries)
    return out_path


def _upload_guide_text() -> str:
    return f"""# Anvil v{VERSION} — Upload-Ready Bundles for Claude & ChatGPT

## 1. Claude Surfaces
- **Claude Cowork / Claude Desktop (Full Plugin — Skills + Subagents + Hooks + MCP):**
  Upload `anvil-claude-plugin-v{VERSION}.plugin` (or `.zip`) via **Claude Desktop → Customize → Plugins → Add → Upload plugin**.
- **Claude Desktop (One-Click Local MCP Extension — All 8 Deterministic Tools):**
  Double-click or drag-and-drop `anvil-claude-desktop-v{VERSION}.mcpb` into Claude Desktop (**Settings → Extensions**). Uses pure Python 3.9+ stdlib with zero pip/npm packages or API keys.
- **Claude Code CLI:**
  Unzip `anvil-claude-plugin-v{VERSION}.zip` and run `claude plugin validate <dir>` or install via `/plugin marketplace add`.
- **Claude.ai Web (Remote MCP Connector, optional):**
  Run `ANVIL_MCP_TOKEN=<secret> anvil mcp-http --port 8765`, expose `/mcp` over HTTPS (e.g., Cloudflare Tunnel), and add the HTTPS URL under **Settings → Connectors**.

## 2. ChatGPT & OpenAI Codex Surfaces
- **ChatGPT Web / Workspace / OpenAI Developer Portal (Skills + Portable Stdlib Toolkit):**
  Upload `anvil-chatgpt-plugin-v{VERSION}.zip` via **ChatGPT → Plugins → Upload plugin** (or OpenAI Platform Plugins portal). Conforms to Agent Plugins 1.0 (`plugin.json` + `extensions.com.openai`) + `.codex-plugin/plugin.json` and intentionally omits local-only `stdio` MCP entries so web validation passes cleanly.
- **ChatGPT Web (Live 8-Tool Remote MCP Connector, optional):**
  Run `ANVIL_MCP_TOKEN=<secret> anvil mcp-http --port 8765`, expose `https://<your-domain>/mcp` over HTTPS, and connect it in **ChatGPT → Settings → Plugins/Connectors → Custom MCP Connector** with Bearer auth.
- **OpenAI Codex CLI / IDE (Full Skills + Local Stdio MCP Server):**
  Upload or unpack `anvil-codex-mcp-plugin-v{VERSION}.zip` (includes `mcp.json` wired to `./scripts/run-mcp.sh`).
"""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_all(root: Path = REPO_ROOT, out_dir: Optional[Path] = None) -> Dict[str, Any]:
    check = sync_versions(root)
    versions = check["versions"]
    missing = sorted(RELEASE_VERSION_FILES - versions.keys())
    if check["status"] != "pass" or not check["in_sync"] or missing:
        message = check.get("error")
        if not message:
            message = "Release manifests must contain matching, valid versions."
            if missing:
                message += " Missing valid release versions: " + ", ".join(missing) + "."
        return {"status": "error", "error": message, "versions": versions}
    source_version = versions["server/__init__.py"]
    if source_version != VERSION:
        return {
            "status": "error",
            "error": (
                f"Source version {source_version} differs from the loaded runtime version {VERSION}. "
                "Run scripts/build-dist.py in a fresh Python process from the source checkout. "
                "If the versions still differ, pass -X pycache_prefix=<empty-dir> to Python."
            ),
            "versions": versions,
        }
    dest = (out_dir or (root / "dist")).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    artifacts: List[Path] = []
    artifacts.extend(_build_claude_plugin(root, dest))
    artifacts.append(_build_claude_mcpb(root, dest))
    artifacts.append(_build_chatgpt_bundle(root, dest, include_mcp=False))
    artifacts.append(_build_chatgpt_bundle(root, dest, include_mcp=True))

    guide_path = dest / "UPLOAD-GUIDE.md"
    guide_path.write_text(_upload_guide_text(), encoding="utf-8")

    checksum_lines = [f"{_sha256_file(p)}  {p.name}" for p in artifacts]
    sums_path = dest / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    return {
        "status": "pass",
        "version": VERSION,
        "out_dir": str(dest),
        "artifacts": [
            {"name": p.name, "path": str(p), "bytes": p.stat().st_size, "sha256": _sha256_file(p)}
            for p in artifacts
        ],
        "guide": str(guide_path),
        "checksums": str(sums_path),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build upload-ready Claude and ChatGPT plugin bundles")
    parser.add_argument("--out-dir", default=None, help="Output directory (default ./dist)")
    ns = parser.parse_args(argv)
    out = Path(ns.out_dir) if ns.out_dir else None
    result = build_all(REPO_ROOT, out)
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
