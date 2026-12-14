"""Ranked structural repo-map, cross-file import graph, and active DOX AGENTS.md chain."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..common import iter_source_files, resolve_repo_root

MAP_EXTENSIONS = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".go", ".rs", ".sh")

JS_EXPORT_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|interface|type|const|let)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)
JS_IMPORT_RE = re.compile(r"""(?:import\s+.*?\s+from\s+|require\s*\(\s*)['"]([^'"]+)['"]""")
GO_FUNC_RE = re.compile(r"^\s*(?:func\s+(?:\([^)]+\)\s*)?|type\s+)([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
RS_ITEM_RE = re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
SH_FUNC_RE = re.compile(r"^\s*(?:function\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)\s*\{", re.MULTILINE)


def _format_py_top_node(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.ClassDef):
        methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("__")]
        return f"class {node.name}({', '.join(methods[:5])})" if methods else f"class {node.name}"
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
        args = [a.arg for a in node.args.args[:4]]
        return f"def {node.name}({', '.join(args)})"
    return None


def _extract_python(text: str) -> Tuple[List[str], List[str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return [], []
    symbols = [s for s in (_format_py_top_node(n) for n in tree.body) if s]
    imports: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module.split(".")[0])
    return symbols, imports


def _extract_file_info(path: Path) -> Tuple[List[str], List[str], int]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return [], [], 0
    loc, ext = len(text.splitlines()), path.suffix.lower()
    if ext == ".py":
        syms, imps = _extract_python(text)
        return syms, imps, loc
    if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs"):
        return [m.group(1) for m in JS_EXPORT_RE.finditer(text)][:12], [Path(m.group(1)).stem for m in JS_IMPORT_RE.finditer(text)], loc
    regex_map = {".go": GO_FUNC_RE, ".rs": RS_ITEM_RE, ".sh": SH_FUNC_RE}
    pat = regex_map.get(ext)
    return ([m.group(1) for m in pat.finditer(text)][:12], [], loc) if pat else ([], [], loc)


def _pagerank(nodes: List[str], edges: Dict[str, Set[str]], iterations: int = 10) -> Dict[str, float]:
    n = len(nodes)
    if n == 0:
        return {}
    damping = 0.85
    scores = {u: 1.0 / n for u in nodes}
    inbound: Dict[str, List[str]] = {u: [] for u in nodes}
    for src, targets in edges.items():
        for dst in targets:
            if dst in inbound:
                inbound[dst].append(src)
    for _ in range(iterations):
        scores = {
            u: (1.0 - damping) / n + damping * sum(scores[src] / (len(edges.get(src, set())) or 1) for src in inbound[u])
            for u in nodes
        }
    return scores


def find_dox_chain(repo_root: Path, cwd: Path) -> List[str]:
    """Walk from cwd up to repo_root collecting AGENTS.md / GEMINI.md contracts (root-first)."""
    chain: List[str] = []
    cur, root = cwd.resolve(), repo_root.resolve()
    visited: Set[Path] = set()
    while cur not in visited:
        visited.add(cur)
        for name in ("AGENTS.md", "GEMINI.md"):
            cand = cur / name
            if cand.is_file():
                chain.append(str(cand.relative_to(root)) if str(cand).startswith(str(root)) else str(cand))
        if cur == root or cur.parent == cur:
            break
        cur = cur.parent
    chain.reverse()
    return chain


def _build_import_edges(rel_paths: List[str], imports_by_file: Dict[str, List[str]], stem_to_files: Dict[str, List[str]]) -> Dict[str, Set[str]]:
    edges: Dict[str, Set[str]] = {r: set() for r in rel_paths}
    for src, imps in imports_by_file.items():
        for imp in imps:
            edges[src].update(dst for dst in stem_to_files.get(imp, []) if dst != src)
    return edges


def run_repo_map(cwd: Optional[str] = None, max_files: int = 30, focus: Optional[str] = None) -> Dict[str, Any]:
    start = Path(cwd or ".").expanduser().resolve()
    repo = resolve_repo_root(str(start))
    rel_paths: List[str] = []
    symbols_by_file: Dict[str, List[str]] = {}
    imports_by_file: Dict[str, List[str]] = {}
    loc_by_file: Dict[str, int] = {}
    stem_to_files: Dict[str, List[str]] = {}

    for fpath in iter_source_files(repo, MAP_EXTENSIONS):
        rel = str(fpath.relative_to(repo))
        if focus and focus.lower() not in rel.lower():
            continue
        syms, imps, loc = _extract_file_info(fpath)
        rel_paths.append(rel)
        symbols_by_file[rel], imports_by_file[rel], loc_by_file[rel] = syms, imps, loc
        stem_to_files.setdefault(fpath.stem, []).append(rel)

    edges = _build_import_edges(rel_paths, imports_by_file, stem_to_files)
    ranks = _pagerank(rel_paths, edges)
    ranked = sorted(rel_paths, key=lambda r: (ranks.get(r, 0.0), len(symbols_by_file.get(r, []))), reverse=True)
    entries = [{"file": r, "loc": loc_by_file[r], "rank": round(ranks.get(r, 0.0), 4), "symbols": symbols_by_file[r][:8], "imports": sorted(edges[r])[:6]} for r in ranked[:max_files]]
    hubs = [h for h in ({"file": r, "dependents": sum(1 for t in edges.values() if r in t)} for r in ranked[:8]) if h["dependents"] > 0]
    return {"status": "ok", "repo_root": str(repo), "total_source_files": len(rel_paths), "dox_chain": find_dox_chain(repo, start), "top_hubs": hubs[:5], "map": entries}
