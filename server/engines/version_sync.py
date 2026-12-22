"""Inspect release declarations, stage edits and verify the result from disk."""
from __future__ import annotations

import ast
import json
import re
import shutil
import stat
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Dict, NamedTuple, Optional

from ..common import run_proc
from .version_toml import locate_version


PLUGINS = (".antigravity-plugin/plugin.json", ".claude-plugin/plugin.json", ".cursor-plugin/plugin.json",
           ".codex-plugin/plugin.json", "plugin.json")
MARKETPLACE = ".claude-plugin/marketplace.json"
RUNTIME = "server/__init__.py"
TOML = "pyproject.toml"
CANDIDATES = (*PLUGINS, "package.json", MARKETPLACE, RUNTIME, TOML)
NUMBER = r"(?:0|[1-9][0-9]*)"
SEMVER = re.compile(
    rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*))?"
    r"(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?"
)
# SemVer labels such as -canary.1 are not valid Python package versions.
PYTHON_SEMVER = re.compile(
    r"[0-9]+\.[0-9]+\.[0-9]+(?:-(?:a|alpha|b|beta|rc|c|pre|preview|dev)(?:[.-]?[0-9]+)?)?"
    r"(?:\+[a-z0-9]+(?:[.-][a-z0-9]+)*)?", re.IGNORECASE | re.ASCII,
)


class Declaration(NamedTuple):
    version: str
    start: int
    stop: int


def _validate(value: Any) -> str:
    match = SEMVER.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError("Expected a SemVer string such as 1.2.3 or 1.2.3-rc.1")
    for part in (match[1] or "").split("."):
        if part.isdigit() and len(part) > 1 and part.startswith("0"):
            raise ValueError("Invalid SemVer: numeric prerelease identifiers cannot have leading zeros")
    return value


def _unique_keys(pairs: list) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return obj


def _invalid_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant {value}")


def _skip_json_space(text: str, offset: int) -> int:
    while offset < len(text) and text[offset] in " \t\r\n":
        offset += 1
    return offset


def _json_field(text: str, offset: int, key: Any) -> int:
    """Locate a validated object member or array item without reformatting JSON."""
    decoder = json.JSONDecoder()
    is_object = text[offset] == "{"
    cursor = offset + 1
    index = 0
    while cursor < len(text):
        cursor = _skip_json_space(text, cursor)
        name = index
        if is_object:
            name, cursor = decoder.raw_decode(text, cursor)
            cursor = text.index(":", cursor) + 1
            cursor = _skip_json_space(text, cursor)
        if name == key:
            return cursor
        _, cursor = decoder.raw_decode(text, cursor)
        cursor = text.index(",", cursor) + 1
        index += 1
    raise ValueError("Missing JSON member")


def _marketplace_index(data: dict, plugin_name: Optional[str]) -> int:
    plugins = data.get("plugins")
    if not isinstance(plugins, list) or not all(isinstance(p, dict) for p in plugins):
        raise ValueError("Expected a plugins array of objects")
    matches = []
    for i, plugin in enumerate(plugins):
        if plugin.get("source") not in (".", "./"):
            continue
        if plugin_name and plugin.get("name") != plugin_name:
            continue
        if not isinstance(plugin.get("name"), str) or not plugin["name"].strip():
            raise ValueError("Missing local marketplace plugin name")
        matches.append(i)
    if len(matches) != 1:
        raise ValueError("Cannot identify one local marketplace plugin")
    return matches[0]


def _json_version(text: str, data: dict, index: Optional[int]) -> Optional[Declaration]:
    item = data if index is None else data["plugins"][index]
    if "version" not in item:
        return None
    version = _validate(item["version"])
    cursor = _skip_json_space(text, 0)
    if index is not None:
        cursor = _json_field(text, _json_field(text, cursor, "plugins"), index)
    start = _json_field(text, cursor, "version")
    _, stop = json.JSONDecoder().raw_decode(text, start)
    return Declaration(version, start + 1, stop - 1)


def _binds_version(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "VERSION" and not isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.alias):
        return (node.asname or node.name.split(".")[0]) in ("VERSION", "*")
    # Exception handlers, definitions and pattern captures store names as strings.
    return getattr(node, "name", None) == "VERSION" or getattr(node, "rest", None) == "VERSION"


def _bindings(node: ast.AST) -> list:
    """Find module bindings, excluding function and class locals."""
    if _binds_version(node):
        return [node]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return []
    return [binding for child in ast.iter_child_nodes(node) for binding in _bindings(child)]


def _python_version(text: str) -> Optional[Declaration]:
    """Never import a user's module to determine its release version."""
    tree = ast.parse(text)
    compile(tree, RUNTIME, "exec", dont_inherit=True)
    assignments = _bindings(tree)
    if not assignments:
        return None
    if len(assignments) != 1:
        raise ValueError("Multiple VERSION assignments")
    for node in tree.body:
        if isinstance(node, ast.Assign) and node.targets == assignments:
            return _python_literal(text, node.value)
        if isinstance(node, ast.AnnAssign) and node.target is assignments[0]:
            return _python_literal(text, node.value)
    raise ValueError("Expected a single module-level VERSION assignment")


def _python_literal(text: str, value: Optional[ast.expr]) -> Declaration:
    if not isinstance(value, ast.Constant):
        raise ValueError("VERSION must be a static string")
    version = _validate(value.value)
    raw = ast.get_source_segment(text, value)
    if raw not in (f'"{version}"', f"'{version}'"):
        raise ValueError("Expected a simple quoted VERSION")
    # AST columns count UTF-8 bytes, not Unicode characters.
    offsets = [0] + [match.end() for match in re.finditer(r"\r\n?|\n", text)]
    line_start = offsets[value.lineno - 1]
    prefix = text[line_start:].encode()[:value.col_offset].decode()
    start = line_start + len(prefix) + 1
    return Declaration(version, start, start + len(version))


def _declaration(rel: str, text: str, names: dict) -> Optional[Declaration]:
    if rel == TOML:
        span = locate_version(text)
        if span is None:
            return None
        version = _validate(text[slice(*span)])
        if not PYTHON_SEMVER.fullmatch(version):
            raise ValueError("Expected a Python-compatible SemVer such as 1.2.3 or 1.2.3-rc.1")
        return Declaration(version, *span)
    if rel == RUNTIME:
        return _python_version(text)
    return _json_declaration(rel, text, names)


def _json_declaration(rel: str, text: str, names: dict) -> Optional[Declaration]:
    data = json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    if rel in (MARKETPLACE, ".claude-plugin/plugin.json") or (rel in PLUGINS and "name" in data):
        if not isinstance(data.get("name"), str) or not data["name"].strip():
            raise ValueError("Expected a nonempty manifest name")
    names[rel] = data.get("name")
    name = names.get(".claude-plugin/plugin.json") or names.get("plugin.json")
    index = _marketplace_index(data, name) if rel == MARKETPLACE else None
    field = _json_version(text, data, index)
    if field is None and rel != "package.json":
        raise ValueError("Missing plugin version")
    return field


def _inspect(sources: Dict[str, str]) -> Dict[str, Declaration]:
    declarations = {}
    names: Dict[str, str] = {}
    for rel, text in sources.items():
        try:
            field = _declaration(rel, text, names)
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise ValueError(f"{rel}: {exc}") from exc
        if field:
            declarations[rel] = field
    return declarations


def _read_file(path: Path) -> Optional[str]:
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"{path.name}: linked manifest paths are unsupported")
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError(f"{path.name}: expected a regular file")
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeError as exc:
        raise ValueError(f"{path.name}: expected UTF-8") from exc


def _snapshot(repo: Path) -> Dict[str, str]:
    return {rel: text for rel in CANDIDATES if (text := _read_file(repo / rel)) is not None}


def known_versions(repo: Path) -> Dict[str, str]:
    """Keep independent evidence for marketing when one release source is unreadable."""
    versions = {}
    names: dict = {}
    for rel in CANDIDATES:
        try:
            text = _read_file(repo / rel)
            if text is not None:
                field = _declaration(rel, text, names)
                if field:
                    versions[rel] = field.version
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
    return versions


def _edit(sources: dict, fields: Dict[str, Declaration], version: str) -> dict:
    if not fields:
        raise ValueError("No supported static version declarations to update")
    proposed = sources.copy()
    for rel, field in fields.items():
        if field.version != version:
            text = sources[rel]
            proposed[rel] = text[:field.start] + version + text[field.stop:]
    _verify(proposed, dict.fromkeys(fields, version))
    return proposed


def _verify(sources: dict, expected: dict) -> None:
    if {rel: field.version for rel, field in _inspect(sources).items()} != expected:
        raise ValueError("Version verification failed: declarations or values changed")


def _stage_copy(path: Path, staged: Path) -> None:
    # macOS shutil.copy2 drops extended attributes, including Finder tags.
    if sys.platform == "darwin":
        code, _, err = run_proc(["/bin/cp", "-p", str(path.absolute()), str(staged.absolute())])
        if code:
            raise OSError(f"Could not stage {path.name}: {err.strip()}")
    else:
        shutil.copy2(path, staged)


def _stage(path: Path, original: str, replacement: str, stack: ExitStack) -> Path:
    mode = stat.S_IMODE(path.stat().st_mode)
    if not mode & 0o222:
        raise ValueError(f"{path.name}: read-only manifest")
    folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=".anvil-version-", dir=str(path.parent))))
    for name, content in (("original", original), ("new", replacement)):
        staged = folder / name
        _stage_copy(path, staged)
        staged.chmod(0o600)
        staged.write_bytes(content.encode("utf-8"))
        staged.chmod(mode)
    return folder


def _restore(written: list, staged: dict, proposed: dict, repo: Path) -> list:
    failures = []
    for rel in reversed(written):
        path = repo / rel
        try:
            if _read_file(path) != proposed[rel]:
                failures.append(f"{rel} changed independently")
                continue
            (staged[rel] / "original").replace(path)
        except (OSError, ValueError) as exc:
            failures.append(f"{rel}: {exc}")
    return failures


def _apply(repo: Path, sources: dict, proposed: dict, expected: dict) -> list:
    """Stage every replacement first. Recheck disk state before and after promotion."""
    written: list = []
    with ExitStack() as stack:
        staged = {
            rel: _stage(repo / rel, sources[rel], text, stack)
            for rel, text in proposed.items() if sources[rel] != text
        }
        try:
            for rel, folder in staged.items():
                if _read_file(repo / rel) != sources[rel]:
                    raise ValueError(f"{rel} changed during version synchronization")
                (folder / "new").replace(repo / rel)
                written.append(rel)
            current = _snapshot(repo)
            if current != proposed:
                raise ValueError("Manifest contents changed during version synchronization")
            _verify(current, expected)
        except (OSError, ValueError) as exc:
            failures = _restore(written, staged, proposed, repo)
            if failures:
                raise ValueError(f"{exc}. Could not restore: {', '.join(failures)}") from exc
            raise
    return written


def sync_versions(repo: Path, target_version: Optional[str] = None) -> Dict[str, Any]:
    """Read-only comparison unless an explicit, valid SemVer was supplied."""
    try:
        sources = _snapshot(repo)
        fields = _inspect(sources)
        versions = {rel: field.version for rel, field in fields.items()}
        update: Dict[str, Any] = {}
        if target_version is not None:
            target = _validate(target_version)
            proposed = _edit(sources, fields, target)
            versions = dict.fromkeys(fields, target)
            changed = _apply(repo, sources, proposed, versions)
            update = {"target_version": target, "updated": changed}
        unique = sorted(set(versions.values()))
        synced = len(unique) <= 1
        return {"status": "pass" if synced else "fail", "versions": versions, "in_sync": synced,
                "unique_versions": unique, **update}
    except (OSError, ValueError) as exc:
        return {"status": "error", "error": str(exc), "versions": {}, "in_sync": False, "unique_versions": []}
