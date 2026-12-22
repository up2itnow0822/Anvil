"""Pure Tier 0 AST, brace, clone, import-cycle, and DOX-drift analyzers."""
from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

JS_FUNC_START_RE = re.compile(
    r"^\s*(?:export\s+)?(?:pub\s+)?(?:async\s+)?(?:function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)|func\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)|fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:<[^>]+>)?\s*\(([^)]*)\)|(?:const|let)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*=>)"
)
BRACE_BRANCH_RE = re.compile(r"\b(?:if|else\s+if|for|while|case|catch|match)\b|&&|\|\||\?")
EMPTY_CATCH_RE = re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*\}")
DOX_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,8}|[A-Za-z0-9_.-]+/)`")
BRANCH_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)


def _count_params(node: ast.AST) -> int:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return 0
    total = len(node.args.args) + len(node.args.kwonlyargs)
    if total > 0 and node.args.args and node.args.args[0].arg in ("self", "cls"):
        return total - 1
    return total


def py_func_metrics(node: ast.AST) -> Tuple[int, int, int, int]:
    """Return (loc, cyclomatic_complexity, max_nesting, param_count)."""
    start = getattr(node, "lineno", 1)
    loc = max(1, getattr(node, "end_lineno", start) - start + 1)
    state = [1, 0]  # [complexity, max_nest]

    def _walk(cur: ast.AST, depth: int) -> None:
        elif_child = cur.orelse[0] if (isinstance(cur, ast.If) and len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If)) else None
        for child in ast.iter_child_nodes(cur):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            next_depth = depth
            if child is elif_child:
                state[0] += 1
            elif isinstance(child, BRANCH_NODES):
                state[0] += 1
                next_depth = depth + 1
                state[1] = max(state[1], next_depth)
            elif isinstance(child, ast.BoolOp):
                state[0] += max(0, len(child.values) - 1)
            elif isinstance(child, ast.comprehension):
                state[0] += 1 + len(child.ifs)
            _walk(child, next_depth)

    _walk(node, 0)
    return loc, state[0], state[1], _count_params(node)


def _func_limit_issues(rel: str, node: ast.AST, stats: Tuple[int, int, int, int], limits: Dict[str, int]) -> List[Dict[str, Any]]:
    loc, comp, nest, params = stats
    name = getattr(node, "name", "fn")
    line = getattr(node, "lineno", 1)
    checks = (
        (loc > limits["maxFunctionLoc"], "function-loc", "medium", f"`{name}` is {loc} LOC (budget <= {limits['maxFunctionLoc']}).", "Extract cohesive helper functions."),
        (comp > limits["maxComplexity"], "complexity", "medium", f"`{name}` has cyclomatic complexity {comp} (budget <= {limits['maxComplexity']}).", "Flatten branching via early returns or helper functions."),
        (nest > limits["maxNesting"], "nesting-depth", "medium", f"`{name}` reaches nesting depth {nest} (budget <= {limits['maxNesting']}).", "Use guard clauses with early return/continue."),
        (params > limits["maxParams"], "too-many-params", "low", f"`{name}` takes {params} parameters (budget <= {limits['maxParams']}).", "Group related parameters into a config/options object."),
    )
    return [
        {"rule": r, "severity": s, "file": rel, "line": line, "symbol": name, "message": m, "remediation": rem}
        for hit, r, s, m, rem in checks if hit
    ]


def analyze_python_text(text: str, rel: str, limits: Dict[str, int]) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[int, int, int, int]]]:
    issues: List[Dict[str, Any]] = []
    fn_stats: Dict[str, Tuple[int, int, int, int]] = {}
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        issues.append({"rule": "syntax-error", "severity": "high", "file": rel, "line": exc.lineno or 1, "message": f"Python syntax error: {exc.msg}", "remediation": "Fix syntax error."})
        return issues, fn_stats

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stats = py_func_metrics(node)
            fn_stats[node.name] = stats
            issues.extend(_func_limit_issues(rel, node, stats, limits))
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                issues.append({"rule": "silent-failure", "severity": "high", "file": rel, "line": node.lineno, "message": "Bare `except: pass` swallows errors silently.", "remediation": "Catch specific exception types explicitly."})
    return issues, fn_stats


def _extract_brace_sig(match: re.Match[str]) -> Tuple[str, int]:
    pairs = ((1, 2), (3, 4), (5, 6), (7, 8))
    for ng, pg in pairs:
        if match.group(ng):
            raw_p = (match.group(pg) or "").strip()
            return match.group(ng), len([p for p in raw_p.split(",") if p.strip()]) if raw_p else 0
    return "anonymous", 0


def _measure_brace_block(lines: List[str], start_idx: int) -> Tuple[int, int, int]:
    """Return (loc, complexity, max_nesting) for a brace-delimited JS/TS/Go/Rust function."""
    depth, max_depth, comp, opened = 0, 0, 1, False
    end_idx = start_idx
    for i in range(start_idx, len(lines)):
        ln = lines[i]
        end_idx = i
        if "{" in ln:
            opened = True
        depth += ln.count("{") - ln.count("}")
        if opened:
            max_depth = max(max_depth, max(0, depth - 1))
            comp += len(BRACE_BRANCH_RE.findall(ln))
            if depth <= 0:
                break
    return (end_idx - start_idx + 1), comp, max_depth


def _brace_func_issues(rel: str, name: str, line: int, stats: Tuple[int, int, int, int], limits: Dict[str, int]) -> List[Dict[str, Any]]:
    loc, comp, nest, pcount = stats
    checks = (
        (loc > limits["maxFunctionLoc"], "function-loc", "medium", f"`{name}` is {loc} LOC (budget <= {limits['maxFunctionLoc']}).", "Extract cohesive helpers."),
        (comp > limits["maxComplexity"], "complexity", "medium", f"`{name}` has complexity {comp} (budget <= {limits['maxComplexity']}).", "Flatten branching with early returns."),
        (nest > limits["maxNesting"], "nesting-depth", "medium", f"`{name}` reaches nesting depth {nest} (budget <= {limits['maxNesting']}).", "Invert guards to reduce nesting."),
        (pcount > limits["maxParams"], "too-many-params", "low", f"`{name}` takes {pcount} parameters (budget <= {limits['maxParams']}).", "Accept an options object."),
    )
    return [{"rule": r, "severity": s, "file": rel, "line": line, "symbol": name, "message": m, "remediation": rem} for hit, r, s, m, rem in checks if hit]


def analyze_brace_text(text: str, rel: str, limits: Dict[str, int]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for match in EMPTY_CATCH_RE.finditer(text):
        issues.append({
            "rule": "silent-failure", "severity": "high", "file": rel,
            "line": text.count("\n", 0, match.start()) + 1,
            "message": "Empty `catch {}` block silently masks runtime failures.",
            "remediation": "Handle or propagate errors explicitly.",
        })
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        m = JS_FUNC_START_RE.match(line)
        if not m:
            continue
        name, pcount = _extract_brace_sig(m)
        loc, comp, nest = _measure_brace_block(lines, idx)
        issues.extend(_brace_func_issues(rel, name, idx + 1, (loc, comp, nest, pcount), limits))
    return issues


def _normalized_lines(text: str) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        s = raw.strip()
        if s and not s.startswith(("#", "//", "/*", "*", "import ", "from ")):
            out.append((idx, re.sub(r"\s+", " ", s)))
    return out


def detect_clones(files: List[Tuple[str, str]], min_lines: int = 8) -> List[Dict[str, Any]]:
    seen: Dict[str, Tuple[str, int]] = {}
    clones: List[Dict[str, Any]] = []
    reported: Set[Tuple[str, str]] = set()

    for rel, text in files:
        norm = _normalized_lines(text)
        for i in range(0, max(0, len(norm) - min_lines + 1)):
            window = "\n".join(s for _, s in norm[i : i + min_lines])
            if len(window) < 180:
                continue
            digest = hashlib.blake2b(window.encode("utf-8"), digest_size=12).hexdigest()
            start_line = norm[i][0]
            if digest not in seen:
                seen[digest] = (rel, start_line)
                continue
            prev_file, prev_line = seen[digest]
            first, second = sorted((f"{prev_file}:{prev_line}", f"{rel}:{start_line}"))
            pair = (first, second)
            if (prev_file == rel and abs(start_line - prev_line) < min_lines) or pair in reported:
                continue
            reported.add(pair)
            clones.append({
                "rule": "duplicate-block",
                "severity": "medium",
                "file": rel,
                "line": start_line,
                "message": f"Duplicated {min_lines}+ line block also appears at `{prev_file}:{prev_line}`.",
                "remediation": "Extract shared logic into a reusable helper.",
            })
            if len(clones) >= 12:
                return clones
    return clones


def _file_local_imports(fpath: Path, rel: str, mod_to_rel: Dict[str, str]) -> Set[str]:
    targets: Set[str] = set()
    try:
        tree = ast.parse(fpath.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError):
        return targets
    pkg_parts = rel[:-3].split("/")[:-1]
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level > 0:
            base = pkg_parts[: max(0, len(pkg_parts) - node.level + 1)]
            target_mod = ".".join(base + ([node.module] if node.module else []))
        else:
            target_mod = node.module or ""
        dst = mod_to_rel.get(target_mod)
        if dst and dst != rel:
            targets.add(dst)
    return targets


def detect_import_cycles(repo: Path, files: List[Path]) -> List[Dict[str, Any]]:
    py_files = [f for f in files if f.suffix == ".py"]
    mod_to_rel: Dict[str, str] = {}
    for f in py_files:
        rel = str(f.relative_to(repo))
        mod = rel[:-3].replace("/", ".").removesuffix(".__init__") if hasattr(str, "removesuffix") else rel[:-3].replace("/", ".")
        if mod.endswith(".__init__"):
            mod = mod[:-9]
        mod_to_rel[mod] = rel
        mod_to_rel[f.stem] = rel

    graph = {str(f.relative_to(repo)): _file_local_imports(f, str(f.relative_to(repo)), mod_to_rel) for f in py_files}
    cycles: List[Dict[str, Any]] = []
    visiting: Set[str] = set()
    visited: Set[str] = set()
    stack: List[str] = []

    def _dfs(u: str) -> None:
        visiting.add(u)
        stack.append(u)
        for v in sorted(graph.get(u, set())):
            if v in visiting:
                cyc = " -> ".join(stack[stack.index(v) :] + [v])
                cycles.append({"rule": "import-cycle", "severity": "high", "file": u, "line": 1, "message": f"Circular local import detected: {cyc}", "remediation": "Move shared symbols to a lower-layer module."})
            elif v not in visited:
                _dfs(v)
        stack.pop()
        visiting.remove(u)
        visited.add(u)

    for node in sorted(graph):
        if node not in visited:
            _dfs(node)
    return cycles[:8]


def check_dox_drift(repo: Path) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for name in ("AGENTS.md", "GEMINI.md"):
        doc = repo / name
        if not doc.is_file():
            continue
        text = doc.read_text(encoding="utf-8", errors="ignore")
        for match in DOX_PATH_RE.finditer(text):
            ref = match.group(1).strip()
            if "/" not in ref or ref.startswith(("http", "file://", "/", "~")) or "*" in ref or "<" in ref:
                continue
            if not (repo / ref.rstrip("/")).exists():
                issues.append({"rule": "dox-drift", "severity": "low", "file": name, "line": text.count("\n", 0, match.start()) + 1, "message": f"`{name}` references missing path `{ref}`.", "remediation": f"Update `{name}`."})
    return issues[:8]
