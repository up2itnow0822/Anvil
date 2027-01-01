"""Optional quality tools. Bound argument lists without truncating diagnostic coverage."""
from __future__ import annotations

import json
import re
import tempfile
import time
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from ..common import find_cli, iter_source_files, run_proc

Issue = Dict[str, Any]
JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
EXTENSIONS = {"ruff": (".py",), "biome": JS, "eslint": JS, "pyright": (".py",)}
CONFIGS = {
    "ruff": {"ruff.toml", ".ruff.toml", "pyproject.toml"},
    "biome": {"biome.json", "biome.jsonc"},
    "eslint": {"eslint.config" + suffix for suffix in JS} | {
        ".eslintrc", ".eslintrc.json", ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.yaml",
        ".eslintrc.yml", ".eslintignore", "package.json",
    },
    "pyright": {"pyrightconfig.json", "pyproject.toml"},
}
FLAGS = {
    "ruff": ["check", "--no-fix", "--no-fix-only", "--no-cache", "--output-format", "json"],
    "biome": ["check", "--reporter=json", "--max-diagnostics=none", "--no-errors-on-unmatched"],
    "eslint": ["--format", "json"],
    "pyright": ["--outputjson"],
}
TS_ERROR = re.compile(r"^(?:(.+)\((\d+),\d+\):\s+)?error (TS\d+):\s+(.+)$")
RUST_CONFIGS = {"Cargo.toml", "Cargo.lock", "clippy.toml", ".clippy.toml", "rust-toolchain.toml", "rust-toolchain"}
WORKSPACE_HEADER_RE = re.compile(r"^\s*\[workspace\]", re.MULTILINE)


def file_batches(files: List[Path]) -> Iterator[List[str]]:
    """Keep individual commands small on long paths and non-ASCII checkouts."""
    batch: List[str] = []
    size = 0
    for path in files:
        arg = str(path)
        cost = len(arg.encode("utf-8", "surrogateescape")) + 3
        if batch and (len(batch) >= 128 or size + cost > 16000):
            yield batch
            batch, size = [], 0
        batch.append(arg)
        size += cost
    if batch:
        yield batch


def _items(value: Any) -> List[dict]:
    if not isinstance(value, list) or any(not isinstance(v, dict) for v in value):
        raise ValueError("expected a list of diagnostics")
    return value


def _issue(rule: str, high: bool, source: Optional[str], line: Optional[int], message: str) -> Issue:
    if not isinstance(message, str) or not message.strip():
        raise ValueError("missing diagnostic text")
    if source is not None and not isinstance(source, str):
        raise ValueError("invalid diagnostic path")
    if line is not None and (type(line) is not int or line < 1):
        raise ValueError("invalid diagnostic line")
    return {
        "rule": rule, "severity": "high" if high else "medium", "file": source, "line": line,
        "message": message, "remediation": f"Check the {rule.partition(':')[0]} diagnostic and rerun quality.",
    }


def _ruff(report: Any) -> Iterator[Issue]:
    for d in _items(report):
        yield _issue(f"ruff:{d.get('code') or 'lint'}", False, d["filename"], d["location"]["row"], d["message"])


def _biome(report: dict) -> Iterator[Issue]:
    if report.get("summary", {}).get("diagnosticsNotPrinted", 0):
        raise ValueError("truncated Biome report")
    for d in _items(report["diagnostics"]):
        location = d.get("location") or {}
        source = location.get("path")
        # Biome 2.6 uses strings. Earlier JSON reports used a resource and a description.
        if isinstance(source, dict):
            source = source.get("file")
        message = d.get("description") or d["message"]
        line = (location.get("start") or {}).get("line") or None
        yield _issue(f"biome:{d.get('category') or 'check'}", d["severity"] in ("fatal", "error"),
                     source, line, message)


def _eslint(report: Any) -> Iterator[Issue]:
    for entry in _items(report):
        for d in _items(entry["messages"]):
            yield _issue(f"eslint:{d.get('ruleId') or 'lint'}", d["severity"] == 2,
                         entry["filePath"], d.get("line"), d["message"])


def _pyright(report: dict) -> Iterator[Issue]:
    for d in _items(report["generalDiagnostics"]):
        line = (d.get("range") or {}).get("start", {}).get("line")
        yield _issue(f"pyright:{d.get('rule') or 'type'}", d["severity"] == "error",
                     d.get("file"), line + 1 if line is not None else None, d["message"])


def _tsc(text: str) -> Iterator[Issue]:
    for line in text.splitlines():
        match = TS_ERROR.match(line.strip())
        if match:
            source, row, code, message = match.groups()
            yield _issue("tsc:" + code, True, source, int(row) if row else None, message)


def _clippy_rule(code: Optional[str], level: str) -> str:
    if isinstance(code, str) and code:
        return "clippy:" + (code[8:] if code.startswith("clippy::") else code)
    return "clippy:" + level


def _resolve_clippy_path(raw_file: Any, manifest_dir: Path, repo: Path) -> Optional[str]:
    if not isinstance(raw_file, str) or not raw_file:
        return None
    path = Path(raw_file)
    full = path if path.is_absolute() else (manifest_dir / path)
    try:
        return full.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _clippy_span(spans: Any, manifest_dir: Path, repo: Path) -> Tuple[Optional[str], Optional[int]]:
    if not isinstance(spans, list):
        return None, None
    dicts = [s for s in spans if isinstance(s, dict)]
    span = next((s for s in dicts if s.get("is_primary") is True), dicts[0] if dicts else None)
    if span is None:
        return None, None
    source = _resolve_clippy_path(span.get("file_name"), manifest_dir, repo)
    line_start = span.get("line_start")
    line = line_start if type(line_start) is int and line_start >= 1 else None
    return source, line


def _clippy_message(msg: Any, manifest_dir: Path, repo: Path) -> Optional[Issue]:
    if not isinstance(msg, dict):
        raise ValueError("invalid clippy message")
    level = msg.get("level")
    if level not in ("error", "warning"):
        return None
    code_obj = msg.get("code")
    code = code_obj.get("code") if isinstance(code_obj, dict) else None
    spans = msg.get("spans") or []
    if not spans and not code:
        return None
    source, line = _clippy_span(spans, manifest_dir, repo)
    return _issue(_clippy_rule(code, level), level == "error", source, line, msg.get("message", ""))


def _clippy(text: str, manifest_dir: Path, repo: Path) -> List[Issue]:
    finished = False
    items: List[Issue] = []
    seen: Set[Tuple[str, Optional[str], Optional[int], str]] = set()
    for raw in text.splitlines():
        if not raw.strip():
            continue
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("expected clippy JSON object")
        reason = obj.get("reason")
        if reason == "build-finished":
            finished = True
        elif reason == "compiler-message":
            issue = _clippy_message(obj.get("message"), manifest_dir, repo)
            if issue is None:
                continue
            key = (issue["rule"], issue["file"], issue["line"], issue["message"])
            if key not in seen:
                seen.add(key)
                items.append(issue)
    if not finished:
        raise ValueError("clippy did not emit build-finished")
    return items


JSON_READERS = {"ruff": _ruff, "biome": _biome, "eslint": _eslint, "pyright": _pyright}


def _parse(name: str, code: int, text: str, repo: Path, manifest_dir: Path) -> List[Issue]:
    if name == "clippy":
        if code not in (0, 101):
            raise ValueError("clippy did not complete")
        return _clippy(text, manifest_dir, repo)
    if name == "tsc":
        if code not in (0, 1, 2):
            raise ValueError("compiler did not complete")
        return list(_tsc(text))
    if code not in (0, 1):
        raise ValueError("analyzer did not complete")
    report = json.loads(text)
    items = list(JSON_READERS[name](report))
    if name in ("biome", "pyright"):
        summary = report.get("summary", {})
        errors = summary.get("errors" if name == "biome" else "errorCount", 0)
        if errors > sum(d["severity"] == "high" for d in items):
            raise ValueError("missing error diagnostics")
    return items


def parse_report(
    name: str, repo: Path, code: int, text: str, manifest_dir: Optional[Path] = None,
) -> List[Issue]:
    """A nonzero exit without a usable diagnostic cannot be credited as a clean run."""
    try:
        items = _parse(name, code, text, repo, manifest_dir or repo)
        if code and not items:
            raise ValueError("missing diagnostics")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError(f"{name} did not return a complete report (exit {code}).") from exc
    for item in items:
        source = item["file"]
        if source and Path(source).is_absolute():
            try:
                item["file"] = Path(source).relative_to(repo).as_posix()
            except ValueError:
                continue
    return items


def _execute(cmd: List[str], repo: Path, deadline: float) -> Tuple[int, str]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError("The analyzer exceeded its time limit.")
    code, out, _ = run_proc(cmd, cwd=repo, timeout=remaining)
    if code == 124:
        raise ValueError("The analyzer exceeded its time limit.")
    return code, out


def _references(config: Path, settings: dict, repo: Path) -> List[Path]:
    references = []
    for entry in _items(settings.get("references", [])):
        path = entry.get("path")
        if not isinstance(path, str) or not path:
            raise ValueError("TypeScript returned an invalid project reference.")
        child = config.parent / path
        if child.is_dir():
            child /= "tsconfig.json"
        child = child.resolve()
        if not child.is_relative_to(repo):
            raise ValueError("A TypeScript project reference is outside the checkout.")
        references.append(child)
    return references


def _check_declarations(exe: str, repo: Path, inputs: Set[Path], deadline: float) -> None:
    # A successful --noEmit check can use declarations from a previous build.
    # The compiler's dry run exits zero even when it would rebuild a dependency.
    for batch in file_batches(sorted(inputs)):
        command = [exe, "--build", "--dry", "--pretty", "false", "--locale", "en", *batch]
        code, text = _execute(command, repo, deadline)
        lines = [s.strip() for s in text.splitlines() if s.strip()]
        if code or not lines or not all(re.search(r" - Project '.+' is up to date$", s) for s in lines):
            raise ValueError("Referenced declarations may be stale. Build the project references and rerun quality.")


def _compile(exe: str, repo: Path, configs: List[Path], deadline: float) -> Iterator[List[Issue]]:
    # tsc -p does not check referenced projects. Let tsc resolve JSONC and extends,
    # then check each project once without invoking a build that writes outputs.
    todo = list(reversed(configs))
    projects: Dict[Path, List[Path]] = {}
    dependencies: Set[Path] = set()
    while todo:
        config = todo.pop()
        if config in projects:
            continue
        command = [exe, "--project", str(config), "--pretty", "false"]
        code, text = _execute([*command, "--showConfig"], repo, deadline)
        if code:
            yield parse_report("tsc", repo, code, text)
            projects[config] = []
            continue
        settings = json.loads(text)
        if not isinstance(settings, dict) or not isinstance(settings.get("compilerOptions"), dict):
            raise ValueError("TypeScript did not return a project configuration.")
        projects[config] = _references(config, settings, repo)
        todo.extend(projects[config])
        if settings.get("files"):  # Pure solution files do not consume declarations.
            dependencies.update(projects[config])
        if settings["compilerOptions"].get("noCheck"):
            command.extend(["--noCheck", "false"])
        # Incremental state, profiling and tracing can write even under --noEmit.
        with tempfile.TemporaryDirectory(prefix="anvil-tsc-") as folder:
            command.extend(["--noEmit", "--tsBuildInfoFile", str(Path(folder) / "build.tsbuildinfo"),
                            "--generateTrace", "null", "--generateCpuProfile", "null"])
            yield parse_report("tsc", repo, *_execute(command, repo, deadline))
    try:
        TopologicalSorter(projects).prepare()
    except CycleError as exc:
        raise ValueError("TypeScript project references form a cycle.") from exc
    _check_declarations(exe, repo, dependencies, deadline)


def _incomplete(name: str, reason: str) -> Issue:
    issue = _issue(f"{name}:incomplete", True, None, None, reason)
    issue["remediation"] = f"Check the {name} installation and project configuration. Rerun quality."
    return issue


def _analyze(name: str, repo: Path, files: List[Path], findings: List[Issue]) -> dict:
    if not files:
        return {"status": "skipped", "reason": "no tsconfig.json" if name == "tsc" else "no matching files"}
    exe = find_cli(name, repo)
    if not exe:
        return {"status": "skipped", "reason": "not installed"}
    run = {"status": "complete", "completed_batches": 0}
    deadline = time.monotonic() + (20 if name in ("pyright", "tsc") else 15)
    try:
        if name == "tsc":
            run["scope"] = "project"
            for issues in _compile(exe, repo, files, deadline):
                findings.extend(issues)
                run["completed_batches"] += 1
            if any(issue["rule"] == "tsc:TS6305" for issue in findings):
                raise ValueError("Referenced declarations are unavailable. Build the project references and rerun quality.")
        else:
            run["submitted_files"] = 0
            for batch in file_batches(files):
                run["submitted_files"] += len(batch)
                command = [exe, *FLAGS[name], *batch]
                findings.extend(parse_report(name, repo, *_execute(command, repo, deadline)))
                run["completed_batches"] += 1
    except (ValueError, OSError, RuntimeError) as exc:
        # Do not include a tool's stderr or invalid JSON. It can contain source text.
        reason = str(exc) if type(exc) is ValueError else f"{name} could not run or return readable output."
        run.update(status="incomplete", reason=reason)
        findings.append(_incomplete(name, reason))
    return run


def _discover_cargo_projects(repo: Path) -> List[Tuple[Path, bool]]:
    manifests = sorted(
        (p for p in iter_source_files(repo, (".toml",)) if p.name == "Cargo.toml"),
        key=lambda p: (len(p.parts), p.as_posix()),
    )
    workspace_roots: List[Path] = []
    projects: List[Tuple[Path, bool]] = []
    for manifest in manifests:
        text = manifest.read_text(encoding="utf-8", errors="ignore")
        is_ws = bool(WORKSPACE_HEADER_RE.search(text))
        parent = manifest.parent
        if not is_ws and any(parent.is_relative_to(ws) for ws in workspace_roots):
            continue
        if is_ws:
            workspace_roots.append(parent)
        projects.append((manifest, is_ws))
    return projects


def _run_clippy_manifest(
    cargo: str, repo: Path, manifest: Path, is_ws: bool, deadline: float,
) -> List[Issue]:
    manifest_dir = manifest.parent
    lockfile = manifest_dir / "Cargo.lock"
    had_lockfile = lockfile.exists()
    cmd = [cargo, "clippy", "--manifest-path", str(manifest), "--offline", "--all-targets", "--no-deps", "--message-format=json"]
    if is_ws:
        cmd.append("--workspace")
    if had_lockfile:
        cmd.append("--locked")
    try:
        if (manifest_dir / "target").exists():
            code, out = _execute(cmd, repo, deadline)
        else:
            with tempfile.TemporaryDirectory(prefix="anvil-clippy-") as folder:
                code, out = _execute([*cmd, "--target-dir", folder], repo, deadline)
        return parse_report("clippy", repo, code, out, manifest_dir=manifest_dir)
    finally:
        if not had_lockfile and lockfile.exists():
            try:
                lockfile.unlink()
            except OSError:
                pass


def _run_clippy(repo: Path, manifests: List[Tuple[Path, bool]], findings: List[Issue]) -> dict:
    if not manifests:
        return {"status": "skipped", "reason": "no Cargo.toml"}
    cargo = find_cli("cargo", repo)
    if not cargo:
        return {"status": "skipped", "reason": "not installed"}
    vcode, _, _ = run_proc([cargo, "clippy", "--version"], cwd=repo, timeout=5)
    if vcode != 0:
        return {"status": "skipped", "reason": "clippy not installed"}
    run: Dict[str, Any] = {"status": "complete", "scope": "project", "completed_batches": 0}
    deadline = time.monotonic() + 60
    try:
        for manifest, is_ws in manifests:
            findings.extend(_run_clippy_manifest(cargo, repo, manifest, is_ws, deadline))
            run["completed_batches"] += 1
    except (ValueError, OSError, RuntimeError) as exc:
        reason = str(exc) if type(exc) is ValueError else "clippy could not run or return readable output."
        run.update(status="incomplete", reason=reason)
        findings.append(_incomplete("clippy", reason))
    return run


def _analyze_clippy(
    repo: Path, target_files: List[Path], changed: Set[str], names: Set[str], findings: List[Issue],
) -> dict:
    cargo_projects = _discover_cargo_projects(repo)
    rust_affected = any(f.suffix.lower() == ".rs" for f in target_files) or bool(names & RUST_CONFIGS)
    if changed and cargo_projects and not rust_affected:
        return {"status": "skipped", "reason": "no matching files"}
    return _run_clippy(repo, cargo_projects, findings)


def run_tier1_quality_linters(
    repo: Path, target_files: List[Path], all_files: List[Path], changed: Set[str],
) -> Tuple[Dict[str, dict], List[Issue]]:
    findings: List[Issue] = []
    runs = {}
    names = {Path(rel).name for rel in changed}
    for name, extensions in EXTENSIONS.items():
        affected = bool(names & CONFIGS[name])
        candidates = all_files if affected else target_files
        files = [f for f in candidates if f.suffix.lower() in extensions]
        runs[name] = _analyze(name, repo, files, findings)
        if affected:
            runs[name]["scope"] = "configuration change"
    configs = [p for p in iter_source_files(repo, (".json",)) if p.name == "tsconfig.json"]
    runs["tsc"] = _analyze("tsc", repo, configs, findings)
    runs["clippy"] = _analyze_clippy(repo, target_files, changed, names, findings)
    return runs, findings
