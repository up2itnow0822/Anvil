"""Extract source declarations and resolve imports within an indexed checkout."""
from __future__ import annotations

import ast
import posixpath
import re
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, NamedTuple, Optional, Set

JS_EXTENSIONS = (".js", ".jsx", ".mjs", ".cjs")
TS_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts")
TS_EXTENSIONLESS = (".ts", ".tsx", ".d.ts", ".js", ".jsx")
ECMASCRIPT_EXTENSIONS = JS_EXTENSIONS + TS_EXTENSIONS
JS_SOURCE_FALLBACKS = (".jsx", ".mjs", ".cjs", *TS_EXTENSIONS)
MAP_EXTENSIONS = (*ECMASCRIPT_EXTENSIONS, ".py", ".lean", ".c", ".h", ".go", ".rs", ".sh")

JS_SYMBOL_RE = re.compile(
    r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?"
    r"(?:function|class|interface|type|const|let|enum|namespace)\s+([\w$]+)",
    re.MULTILINE,
)
JS_COMMENT = r"//[^\r\n]*|/\*[\s\S]*?\*/"
JS_GAP = rf"(?:\s|{JS_COMMENT})*"
JS_IDENTIFIER = r"(?:[^\W\d]|\$)[\w$]*"
JS_BINDINGS = rf"(?:\{{[^}};]*\}}|\*(?:{JS_GAP}as\b{JS_GAP}{JS_IDENTIFIER})?)"
JS_FROM = rf"{JS_GAP}from\b{JS_GAP}"
JS_IMPORT = (
    rf"import\b{JS_GAP}(?:(?:type\b{JS_GAP})?"
    rf"(?:{JS_IDENTIFIER}(?:{JS_GAP},{JS_GAP}{JS_BINDINGS})?|{JS_BINDINGS}){JS_FROM})?"
)
JS_EXPORT = rf"export\b{JS_GAP}(?:type\b{JS_GAP})?{JS_BINDINGS}{JS_FROM}"
JS_CALL = rf"(?:(?P<require>require)|(?P<dynamic>import))\b{JS_GAP}\({JS_GAP}"
JS_IMPORT_RE = re.compile(
    rf"""(?<![\w$.])(?:{JS_IMPORT}|{JS_EXPORT}|{JS_CALL})"""
    r"""(?P<quote>['"])(?P<specifier>[^'"\r\n]+)(?P=quote)"""
    rf"""(?(require)(?={JS_GAP}(?:,{JS_GAP})?\)))(?(dynamic)(?={JS_GAP}[,)]))"""
    rf"""|{JS_COMMENT}|"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'|`(?:\\[\s\S]|[^`\\])*`""",
)
TS_SUBSTITUTIONS = {
    ".js": (".ts", ".tsx", ".d.ts", ".js", ".jsx"),
    ".jsx": (".tsx", ".ts", ".d.ts", ".jsx", ".js"),
    ".mjs": (".mts", ".d.mts", ".mjs"),
    ".cjs": (".cts", ".d.cts", ".cjs"),
}
LEAN_IMPORT_RE = re.compile(
    r"^[ \t]*(?:(?:public|private|meta)[ \t]+)*import[ \t]+([\w']+(?:\.[\w']+)*)", re.MULTILINE,
)
LEAN_SYMBOL_RE = re.compile(
    r"^[ \t]*(?:@\[[^\]\n]*\][ \t]*)?(?:(?:private|protected|noncomputable|unsafe|partial)[ \t]+)*"
    r"(?:def|abbrev|theorem|lemma|axiom|opaque|inductive|structure|class|instance)[ \t]+"
    r"([\w'!?]+(?:\.[\w'!?]+)*)",
    re.MULTILINE,
)
LEAN_TRIVIA_RE = re.compile(r'/-|--[^\n]*|"(?:\\.|[^"\\])*"')
LEAN_BLOCK_TOKEN_RE = re.compile(r"/-|-/")
C_TRIVIA_RE = re.compile(r"""//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""")
C_INCLUDE_RE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*"([^"\r\n]+)"', re.MULTILINE)
C_SYMBOL_RE = re.compile(
    r"^[ \t]*(?:#[ \t]*define[ \t]+([A-Za-z_]\w*)"
    r"|typedef[ \t]+[^;{}\n]+[ \t*]([A-Za-z_]\w*)[ \t]*;"
    r"|(?:struct|union|enum)[ \t]+([A-Za-z_]\w*)\s*(?=[;{])"
    r"|(?!(?:return|if|while|switch|for)\b)(?:[A-Za-z_]\w*(?:\s+|\*+))+\**[ \t]*([A-Za-z_]\w*)"
    r"[ \t]*\([^;{}]*\)\s*(?=[;{]))",
    re.MULTILINE,
)
OTHER_SYMBOLS = {
    ".go": re.compile(r"^\s*(?:func\s+(?:\([^)]+\)\s*)?|type\s+)([A-Za-z_]\w*)", re.MULTILINE),
    ".rs": re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl)\s+([A-Za-z_]\w*)", re.MULTILINE),
    ".sh": re.compile(r"^\s*(?:function\s+)?([A-Za-z_]\w*)\s*\(\s*\)\s*\{", re.MULTILINE),
}


class SourceInfo(NamedTuple):
    symbols: List[str]
    imports: Set[str]
    loc: int


class PythonPackage(NamedTuple):
    tree: Optional[ast.Module]
    loc: int
    bindings: Set[str]


def _format_py_top_node(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.ClassDef):
        methods = [
            n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not n.name.startswith("__")
        ]
        return f"class {node.name}({', '.join(methods[:5])})" if methods else f"class {node.name}"
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
        args = [a.arg for a in node.args.args[:4]]
        return f"def {node.name}({', '.join(args)})"
    return None


def _first_known(candidates: Iterable[str], known: Set[str]) -> Optional[str]:
    return next((candidate for candidate in candidates if candidate in known), None)


def _python_target(module: str, known: Set[str]) -> Optional[str]:
    return _first_known((f"{module}/__init__.py", f"{module}.py"), known)


def _assigned_names(target: ast.AST) -> Iterable[str]:
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from _assigned_names(element)
    elif isinstance(target, ast.Starred):
        yield from _assigned_names(target.value)


def _statement_bindings(statement: ast.stmt) -> Iterable[str]:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        yield statement.name
    elif isinstance(statement, ast.Assign):
        for target in statement.targets:
            yield from _assigned_names(target)
    elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
        yield from _assigned_names(statement.target)
    elif isinstance(statement, (ast.Import, ast.ImportFrom)):
        for alias in statement.names:
            yield alias.asname or alias.name.split(".")[0]


def _package_bindings(tree: Optional[ast.Module]) -> Set[str]:
    bindings: Set[str] = set()
    for statement in tree.body if tree else []:
        if isinstance(statement, ast.Delete):
            bindings.difference_update(name for target in statement.targets for name in _assigned_names(target))
        else:
            bindings.update(_statement_bindings(statement))
    return bindings


def _python_package_targets(
    names: List[ast.alias], base: str, current: str, known: Set[str], packages: Dict[str, PythonPackage],
) -> Set[str]:
    package = _python_target(base, known)
    if package is not None and package == f"{base}.py":
        return {package}
    # Relative imports in an initializer can create the package bindings.
    bindings = packages[package].bindings if package in packages and package != current else set()
    targets: Set[str] = set()
    for name in names:
        target = package
        if name.name not in bindings:
            target = _python_target(f"{base}/{name.name}", known) or package
        if target:
            targets.add(target)
    return targets


def _python_from_import(
    node: ast.ImportFrom, source: PurePosixPath, known: Set[str], packages: Dict[str, PythonPackage],
) -> Set[str]:
    parents = source.parent.parts
    if node.level > len(parents):
        return set()
    module = (node.module or "").replace(".", "/")
    if node.level:
        roots = ("/".join(parents[:len(parents) + 1 - node.level]),)
    else:
        roots = ("", "src")

    for root in roots:
        base = posixpath.join(root, module).rstrip("/")
        targets = _python_package_targets(node.names, base, source.as_posix(), known, packages)
        if targets:
            return targets
    return set()


def _parse_python(text: str) -> Optional[ast.Module]:
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def _extract_python(
    tree: Optional[ast.Module], source: PurePosixPath, known: Set[str], packages: Dict[str, PythonPackage], loc: int,
) -> SourceInfo:
    if tree is None:
        return SourceInfo([], set(), loc)
    symbols = [symbol for node in tree.body if (symbol := _format_py_top_node(node))]
    imports: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name.replace(".", "/")
                target = _python_target(module, known) or _python_target(f"src/{module}", known)
                if target:
                    imports.add(target)
        elif isinstance(node, ast.ImportFrom):
            imports.update(_python_from_import(node, source, known, packages))
    return SourceInfo(symbols, imports, loc)


def _local_path(source: PurePosixPath, target: str) -> str:
    return posixpath.normpath(posixpath.join(source.parent.as_posix(), target))


def _extensionless_candidates(path: str, typescript: bool) -> Iterable[str]:
    index = posixpath.normpath(posixpath.join(path, "index"))
    if not typescript:
        yield f"{path}.js"
        yield f"{index}.js"
    extensions = TS_EXTENSIONLESS if typescript else JS_SOURCE_FALLBACKS
    for stem in (path, index):
        for extension in extensions:
            yield stem + extension


def _js_target(source: PurePosixPath, specifier: str, known: Set[str]) -> Optional[str]:
    if not specifier.startswith(("./", "../")):
        return None
    path = _local_path(source, specifier)
    base, suffix = posixpath.splitext(path)
    typescript = source.suffix.lower() in TS_EXTENSIONS
    replacements = TS_SUBSTITUTIONS.get(suffix)
    if replacements:
        alternate = tuple(base + extension for extension in replacements)
        candidates = alternate if typescript else (path, *alternate)
        return _first_known(candidates, known)
    if suffix in TS_EXTENSIONS:
        return path if path in known else None
    return _first_known(_extensionless_candidates(path, typescript), known)


def _lean_comment_end(text: str, start: int) -> int:
    depth = 1
    for match in LEAN_BLOCK_TOKEN_RE.finditer(text, start):
        depth += 1 if match.group() == "/-" else -1
        if depth == 0:
            return match.end()
    return len(text)


def _blank_comment(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def _without_lean_trivia(text: str) -> str:
    segments: List[str] = []
    pos = 0
    while match := LEAN_TRIVIA_RE.search(text, pos):
        segments.append(text[pos:match.start()])
        token = match.group()
        pos = _lean_comment_end(text, match.end()) if token == "/-" else match.end()
        segments.append(_blank_comment(text[match.start():pos]))
    return "".join((*segments, text[pos:]))


def _extract_c(text: str, source: PurePosixPath, known: Set[str], loc: int) -> SourceInfo:
    code = C_TRIVIA_RE.sub(
        lambda match: _blank_comment(match.group()) if match.group().startswith("/") else match.group(), text,
    )
    names = (next(name for name in match.groups() if name) for match in C_SYMBOL_RE.finditer(code))
    imports = {_local_path(source, match.group(1)) for match in C_INCLUDE_RE.finditer(code)} & known
    return SourceInfo(list(dict.fromkeys(names)), imports, loc)


def _source_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _read_source(
    path: Path, source: PurePosixPath, known: Set[str], packages: Dict[str, PythonPackage],
) -> SourceInfo:
    package = packages.get(source.as_posix())
    if package is not None:
        return _extract_python(package.tree, source, known, packages, package.loc)

    text = _source_text(path)
    ext, loc = source.suffix.lower(), len(text.splitlines())
    if ext == ".py":
        return _extract_python(_parse_python(text), source, known, packages, loc)
    if ext in ECMASCRIPT_EXTENSIONS:
        symbols = JS_SYMBOL_RE.findall(text)
        specifiers = (match.group("specifier") for match in JS_IMPORT_RE.finditer(text))
        imports = {target for specifier in specifiers if specifier and (target := _js_target(source, specifier, known))}
        return SourceInfo(symbols, imports, loc)
    if ext == ".lean":
        code = _without_lean_trivia(text)
        imports = {module.replace(".", "/") + ".lean" for module in LEAN_IMPORT_RE.findall(code)} & known
        return SourceInfo(LEAN_SYMBOL_RE.findall(code), imports, loc)
    if ext in (".c", ".h"):
        return _extract_c(text, source, known, loc)
    return SourceInfo(OTHER_SYMBOLS[ext].findall(text), set(), loc)


def read_sources(paths: Dict[str, Path]) -> Dict[str, SourceInfo]:
    known = set(paths)
    packages: Dict[str, PythonPackage] = {}
    for relative, path in paths.items():
        if path.name == "__init__.py":
            text = _source_text(path)
            tree = _parse_python(text)
            packages[relative] = PythonPackage(tree, len(text.splitlines()), _package_bindings(tree))
    return {relative: _read_source(path, PurePosixPath(relative), known, packages) for relative, path in paths.items()}
