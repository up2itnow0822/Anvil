"""Ranked structural repo-map, cross-file import graph, and active DOX AGENTS.md chain."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..common import iter_source_files, resolve_repo_root
from .map_sources import MAP_EXTENSIONS, SourceInfo, read_sources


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


def _summarize_map(
    ranked: List[str], details: Dict[str, SourceInfo], edges: Dict[str, Set[str]],
    ranks: Dict[str, float], max_files: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    entries = [
        {
            "file": path,
            "loc": details[path].loc,
            "rank": round(ranks[path], 4),
            "symbols": details[path].symbols[:8],
            "imports": sorted(edges[path])[:6],
        }
        for path in ranked[:max_files]
    ]
    dependents = Counter(target for targets in edges.values() for target in targets)
    hubs = [{"file": path, "dependents": dependents[path]} for path in ranked[:8] if dependents[path]]
    return entries, hubs[:5]


def run_repo_map(cwd: Optional[str] = None, max_files: int = 30, focus: Optional[str] = None) -> Dict[str, Any]:
    start = Path(cwd or ".").expanduser().resolve()
    repo = resolve_repo_root(str(start))
    paths = {
        path.relative_to(repo).as_posix(): path
        for path in iter_source_files(repo, MAP_EXTENSIONS, extra_ignored_dirs=(".lake",))
        if path.is_file()
    }
    details = read_sources(paths)
    edges = {relative: info.imports - {relative} for relative, info in details.items()}
    ranks = _pagerank(list(paths), edges)

    ranked = sorted(paths, key=lambda path: (-ranks[path], -len(details[path].symbols), path))
    if focus:
        needle = focus.replace("\\", "/").casefold()
        ranked = [path for path in ranked if needle in path.casefold()]
    entries, hubs = _summarize_map(ranked, details, edges, ranks, max_files)
    return {
        "status": "ok", "repo_root": str(repo), "total_source_files": len(ranked),
        "project_source_files": len(paths), "dox_chain": find_dox_chain(repo, start),
        "top_hubs": hubs, "map": entries,
    }
