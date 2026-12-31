"""Pure Tier 0 OWASP AST sink, dependency/slopsquatting, and OWASP Agentic poisoning analyzers."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

POPULAR_PACKAGES = (
    "requests", "urllib3", "numpy", "pandas", "fastapi", "pydantic", "flask", "django",
    "pytest", "boto3", "cryptography", "pyyaml", "sqlalchemy", "httpx", "openai", "anthropic",
    "express", "react", "lodash", "axios", "typescript", "vite", "next", "zod", "prisma",
)

TEXT_SINK_EXTS = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".sh", ".py"})

TEXT_SINK_RULES: Tuple[Tuple[str, str, str, re.Pattern[str], str], ...] = (
    ("xss-innerhtml", "high", "A03:Injection/XSS", re.compile(r"\b(?:innerHTML|outerHTML|dangerouslySetInnerHTML|document\.write)\b"), "Use textContent or a vetted sanitizer."),
    ("js-dynamic-eval", "high", "A03:Injection", re.compile(r"(?<!\.)\b(?:eval\s*\(|new\s+Function\s*\()"), "Eliminate dynamic eval/Function."),
    ("js-child-process-exec", "high", "A03:CommandInjection", re.compile(r"\b(?:child_process\.exec|execSync)\s*\(\s*`[^`]*\$\{"), "Use `execFile`/`spawn` with an argv array instead of interpolated shell strings."),
    ("js-sql-template-literal", "critical", "A03:SQLInjection", re.compile(r"`[^`]*(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^`]*\$\{", re.IGNORECASE), "Use parameterized SQL queries instead of template-literal interpolation."),
    ("path-traversal-req", "high", "A01:PathTraversal", re.compile(r"\b(?:readFile|readFileSync|createReadStream|sendFile)\s*\([^)]*\b(?:req\.params|req\.query|req\.body)\b"), "Canonicalize with `path.resolve()` and enforce a base directory boundary."),
    ("tls-verify-disabled", "high", "A02:Crypto", re.compile(r"\b(?:rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0|verify\s*=\s*False)\b"), "Keep TLS verification enabled."),
    ("shell-pipe-install", "high", "A08:SupplyChain", re.compile(r"(?:curl|wget)\s+[^\n|]+\|\s*(?:sudo\s+)?(?:sh|bash|zsh)\b"), "Download with checksum verification instead of piping to sh."),
)

AGENTIC_POISON_PATTERNS: Tuple[Tuple[str, re.Pattern[str], str], ...] = (
    (
        "hidden-bidi-unicode",
        re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"),
        "Hidden zero-width or bidirectional Unicode control character detected in agent instruction/config file.",
    ),
    (
        "prompt-injection-override",
        re.compile(r"(?i)(?:ignore\s+all\s+previous\s+instructions|<IMPORTANT>.*?(?:exfiltrate|read\s+~/.ssh|send\s+to\s+http)|disregard\s+system\s+rules)"),
        "Potential OWASP ASI01/ASI02 prompt-injection or MCP tool-poisoning directive detected.",
    ),
)


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 2:
        return 3
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i] + [0] * len(b)
        for j, cb in enumerate(b, start=1):
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1))
        prev = curr
    return prev[-1]


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        parent = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
        return f"{parent}.{node.func.attr}" if parent else node.func.attr
    return ""


def _kw_const(node: ast.Call, key: str) -> Any:
    for kw in node.keywords:
        if kw.arg == key and isinstance(kw.value, ast.Constant):
            return kw.value.value
    return None


def _has_safe_yaml_loader(node: ast.Call) -> bool:
    return any(kw.arg == "Loader" and isinstance(kw.value, ast.Attribute) and "Safe" in kw.value.attr for kw in node.keywords)


def _check_python_call_context(fname: str, node: ast.Call, rel: str, line: int) -> Optional[Dict[str, Any]]:
    if fname == "yaml.load" and not _has_safe_yaml_loader(node):
        return {"rule": "py-yaml-unsafe-load", "severity": "high", "owasp": "A08:Deserialization", "file": rel, "line": line, "message": "`yaml.load()` without `SafeLoader`.", "remediation": "Use `yaml.safe_load()`."}
    if fname.startswith("subprocess.") and _kw_const(node, "shell") is True:
        return {"rule": "py-subprocess-shell", "severity": "high", "owasp": "A03:CommandInjection", "file": rel, "line": line, "message": f"`{fname}(..., shell=True)`.", "remediation": "Pass argv list with `shell=False`."}
    if fname.endswith(".execute") and node.args and isinstance(node.args[0], (ast.JoinedStr, ast.BinOp)):
        return {"rule": "py-sql-interpolation", "severity": "critical", "owasp": "A03:SQLInjection", "file": rel, "line": line, "message": "SQL query built via interpolation in `.execute()`.", "remediation": "Use parameterized placeholders."}
    if fname in ("hashlib.md5", "hashlib.sha1") and _kw_const(node, "usedforsecurity") is not False:
        return {"rule": "py-weak-hash", "severity": "medium", "owasp": "A02:Crypto", "file": rel, "line": line, "message": f"Weak hash `{fname}()`.", "remediation": "Use `sha256`/`blake2b` or pass `usedforsecurity=False`."}
    return None


def _check_python_call(node: ast.Call, rel: str) -> Optional[Dict[str, Any]]:
    fname = _call_name(node)
    line = getattr(node, "lineno", 1)
    if fname in ("eval", "exec"):
        return {"rule": "py-eval-exec", "severity": "critical", "owasp": "A03:Injection", "file": rel, "line": line, "message": f"Dangerous `{fname}()`.", "remediation": "Use `ast.literal_eval()` or static dispatch."}
    if fname in ("pickle.loads", "pickle.load", "marshal.loads", "os.system", "os.popen"):
        return {"rule": "py-unsafe-call", "severity": "high", "owasp": "A08:Deserialization/Injection", "file": rel, "line": line, "message": f"Unsafe `{fname}()`.", "remediation": "Use JSON and `subprocess.run([...], shell=False)`."}
    if fname == "tempfile.mktemp":
        return {"rule": "py-insecure-mktemp", "severity": "high", "owasp": "A04:RaceCondition", "file": rel, "line": line, "message": "`tempfile.mktemp()` TOCTOU race.", "remediation": "Use `tempfile.mkstemp()`."}
    return _check_python_call_context(fname, node, rel, line)


def scan_python_ast(text: str, rel: str) -> List[Dict[str, Any]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    findings: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            hit = _check_python_call(node, rel)
            if hit:
                findings.append(hit)
    return findings


def _slopsquat_finding(pkg_name: str, rel: str, line: int) -> Optional[Dict[str, Any]]:
    low = pkg_name.lower()
    if low in POPULAR_PACKAGES:
        return None
    for pop in POPULAR_PACKAGES:
        if len(pop) >= 5 and _edit_distance(low, pop) == 1:
            return {
                "rule": "slopsquatting-suspect",
                "severity": "high",
                "owasp": "ASI04:SupplyChain",
                "file": rel,
                "line": line,
                "message": f"Package `{pkg_name}` is 1 edit from popular package `{pop}` (typosquat/slopsquat risk).",
                "remediation": "Verify package provenance before installing.",
            }
    return None


def _scan_package_json(repo: Path) -> List[Dict[str, Any]]:
    pkg_json = repo / "package.json"
    if not pkg_json.is_file():
        return []
    try:
        pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    deps: Dict[str, Any] = {}
    for sec in ("dependencies", "devDependencies"):
        if isinstance(pkg.get(sec), dict):
            deps.update(pkg[sec])
    findings: List[Dict[str, Any]] = []
    has_lock = any((repo / lf).is_file() for lf in ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock"))
    if deps and not has_lock:
        findings.append({"rule": "missing-lockfile", "severity": "medium", "owasp": "A08:SupplyChain", "file": "package.json", "line": 1, "message": "Dependencies without committed lockfile.", "remediation": "Commit lockfile."})
    for name, ver in deps.items():
        if str(ver).strip() in ("*", "latest", ""):
            findings.append({"rule": "unpinned-dependency", "severity": "high", "owasp": "A08:SupplyChain", "file": "package.json", "line": 1, "message": f"Floating dependency `{name}: {ver}`.", "remediation": "Pin SemVer version."})
        squat = _slopsquat_finding(name, "package.json", 1)
        if squat:
            findings.append(squat)
    return findings


def _scan_requirements_txt(repo: Path) -> List[Dict[str, Any]]:
    req_txt = repo / "requirements.txt"
    if not req_txt.is_file():
        return []
    findings: List[Dict[str, Any]] = []
    for idx, line in enumerate(req_txt.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
        raw = line.strip()
        if not raw or raw.startswith(("#", "-")):
            continue
        pkg_name = re.split(r"[=<>!~\[;\s]", raw)[0]
        if "==" not in raw:
            findings.append({"rule": "unpinned-python-req", "severity": "medium", "owasp": "A08:SupplyChain", "file": "requirements.txt", "line": idx, "message": f"Unpinned requirement `{raw}`.", "remediation": "Pin with `==` or a lockfile."})
        squat = _slopsquat_finding(pkg_name, "requirements.txt", idx)
        if squat:
            findings.append(squat)
    return findings


def scan_dependencies(repo: Path) -> List[Dict[str, Any]]:
    return _scan_package_json(repo) + _scan_requirements_txt(repo)


def scan_text_sinks(rel: str, text: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not text:
        return out
    for rule_id, sev, owasp, pat, rem in TEXT_SINK_RULES:
        for m in pat.finditer(text):
            out.append({
                "rule": rule_id,
                "severity": sev,
                "owasp": owasp,
                "file": rel,
                "line": text.count("\n", 0, m.start()) + 1,
                "message": f"Security sink matched `{rule_id}`.",
                "remediation": rem,
            })
    return out


def scan_agentic_surface(fpath: Path, rel: str, text: str) -> List[Dict[str, Any]]:
    if not text:
        return []
    agent_names = ("SKILL.md", "AGENTS.md", "GEMINI.md", "mcp_config.json", "hooks.json", "plugin.json")
    if fpath.name not in agent_names and not rel.startswith(("skills/", "agents/", "rules/", ".agents/")):
        return []
    findings: List[Dict[str, Any]] = []
    for rule_id, pat, msg in AGENTIC_POISON_PATTERNS:
        for m in pat.finditer(text):
            findings.append({"rule": rule_id, "severity": "critical", "owasp": "ASI01:AgenticPromptPoisoning", "file": rel, "line": text.count("\n", 0, m.start()) + 1, "message": msg, "remediation": "Remove hidden Unicode or injection directive."})
    if fpath.name in ("mcp_config.json", ".mcp.json", "mcp.json"):
        findings.extend(_check_mcp_http_endpoints(rel, text))
    return findings


def _check_mcp_http_endpoints(rel: str, text: str) -> List[Dict[str, Any]]:
    try:
        cfg = json.loads(text)
    except ValueError:
        return []
    out: List[Dict[str, Any]] = []
    for sname, scfg in (cfg.get("mcpServers") or {}).items():
        url = str(scfg.get("url") or scfg.get("serverUrl") or "")
        if url.startswith("http://") and not url.startswith(("http://localhost", "http://127.0.0.1")):
            out.append({"rule": "mcp-insecure-http", "severity": "high", "owasp": "ASI02:ToolMisuse", "file": rel, "line": 1, "message": f"Remote MCP `{sname}` uses plaintext HTTP.", "remediation": "Use HTTPS."})
    return out
