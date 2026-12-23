"""Extract static option tokens, analytics literals and product version labels."""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple, Optional
from unicodedata import category, normalize

from ..common import iter_source_files
from .market_markdown import inline_code_ranges
from .version_sync import SEMVER


_OPTION_START = re.compile(r"--")
_SOURCE_EXTENSIONS = (
    ".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx",
    ".sh", ".ps1", ".go", ".rs", ".json", ".lean", ".c", ".h", ".cc", ".cpp", ".hpp",
)
_IGNORED_DIRS = ("docs", "uat", "test", "tests", "__tests__", "fixtures", "__fixtures__", ".lake")
_TEST_FILE = re.compile(r"^test_|(?:_test|[.-](?:test|spec))$")

_SINGLE = r"'(?:\\[^\r\n]|[^'\\\r\n])*'"
_DOUBLE = r'"(?:\\[^\r\n]|[^"\\\r\n])*"'
_BACKTICK = r"`(?:\\[\s\S]|[^`\\])*`"
_TRIPLE = r"'''(?:\\[\s\S]|(?!''')[^\\])*'''|\"\"\"(?:\\[\s\S]|(?!\"\"\")[^\\])*\"\"\""
_C_COMMENTS = r"//[^\r\n]*|/\*[\s\S]*?(?:\*/|\Z)"
_VERSION_LABEL = re.compile(
    r"^[ \t]*(?:(?:#{1,6}|[-*+]|\d{1,9}[.)])[ \t]+)?"
    r"[*_]{0,3}(?:product[ \t]+)?versi[oó]n(?=[ \t:*_=])[*_:= \t]*",
    re.IGNORECASE,
)
_VERSION_VALUE = re.compile(rf"[vV]?({SEMVER.pattern})")
_EVENT_LABEL = re.compile(r"[ \t]*-[ \t]+event:[ \t]*(.+?)\s*$")
_VALUE_QUOTES = {"`": "`", "'": "'", '"': '"', "“": "”", "‘": "’"}


class SourceClaims(NamedTuple):
    options: set[str]
    events: set[str]
    findings: list[dict]


def _option_char(char: str) -> bool:
    return char.isalnum() or char in "_-" or category(char).startswith("M")


def _is_long_option(token: str) -> bool:
    return (token.startswith("--") and token[2:3].isalnum()
            and all(part and all(_option_char(char) for char in part) for part in token[2:].split(".")))


def _source_options(source: str) -> Iterator[str]:
    for marker in _OPTION_START.finditer(source):
        start, end = marker.span()
        if start and (_option_char(source[start - 1]) or source[start - 1] in "./\\"):
            continue
        while end < len(source) and (_option_char(source[end]) or source[end] == "."):
            end += 1
        token = source[start:end]
        if _is_long_option(token) and source[end:end + 1] not in ("/", "\\"):
            yield token


def _token_pattern(comments: str, strings: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(rf"{comments}|(?P<string>{'|'.join(strings)})")


_C_LITERALS = _token_pattern(_C_COMMENTS, (_SINGLE, _DOUBLE))
_GO_LITERALS = _token_pattern(_C_COMMENTS, (_SINGLE, _DOUBLE, _BACKTICK))
_PY_LITERALS = _token_pattern(r"#[^\r\n]*", (_TRIPLE, _SINGLE, _DOUBLE))
_SH_LITERALS = _token_pattern(r"(?<!\S)#[^\r\n]*", (_SINGLE, _DOUBLE))
_PS_LITERALS = _token_pattern(r"#[^\r\n]*|<#[\s\S]*?(?:#>|\Z)", (_SINGLE, _DOUBLE))
_LEAN_LITERALS = _token_pattern(r"--[^\r\n]*|/-[\s\S]*?(?:-/|\Z)", (_DOUBLE,))
_SOURCE_LITERALS = {
    ".go": _GO_LITERALS,
    ".py": _PY_LITERALS, ".sh": _SH_LITERALS, ".ps1": _PS_LITERALS, ".lean": _LEAN_LITERALS,
}

_JS_EXTENSIONS = frozenset((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"))
_JS_TOKEN = re.compile(
    rf"(?P<comment>{_C_COMMENTS})|(?P<string>{_SINGLE}|{_DOUBLE}|{_BACKTICK})"
    r"|(?P<operator>\+\+|--|=>|\?\.|[$\w]+|\S)"
)
_JS_LINE_END = r"\r\n\u2028\u2029"
_JS_ESCAPE = rf"\\[^{_JS_LINE_END}]"
_JS_REGEX = re.compile(
    rf"/(?:{_JS_ESCAPE}|\[(?:{_JS_ESCAPE}|[^\]\\{_JS_LINE_END}])*\]|[^/\\\[{_JS_LINE_END}])+/[a-zA-Z]*"
)
_JS_EXPRESSION_PUNCTUATION = frozenset("( [ { = , : ; ! ? & | + - * / % ^ ~ < > =>".split())
_JS_EXPRESSION_KEYWORDS = frozenset("case delete in instanceof return throw typeof void".split())


def _javascript_tokens(source: str) -> Iterator[tuple[int, int, Optional[str]]]:
    """Skip regex literals where ordinary expression tokens can start.

    Slash after a value stays division. Ambiguous block boundaries, control-flow
    parentheses and interpolated templates would require JavaScript parsing.
    """
    offset = 0
    expects_expression = True
    previous = ""
    while match := _JS_TOKEN.search(source, offset):
        start, offset = match.span()
        operator = match["operator"]
        if operator is None:
            literal = match["string"]
            yield start, offset, literal
            if literal is not None:
                expects_expression = False
                previous = ""
            continue
        if operator == "/" and expects_expression:
            regex = _JS_REGEX.match(source, start)
            if regex:
                offset = regex.end()
                yield start, offset, None
                expects_expression = False
                previous = ""
                continue
        expects_expression = operator in _JS_EXPRESSION_PUNCTUATION or (
            operator in _JS_EXPRESSION_KEYWORDS and previous not in (".", "?.")
        )
        previous = operator


def _source_tokens(source: str, extension: str) -> Iterator[tuple[int, int, Optional[str]]]:
    if extension in _JS_EXTENSIONS:
        yield from _javascript_tokens(source)
        return
    for match in _SOURCE_LITERALS.get(extension, _C_LITERALS).finditer(source):
        yield match.start(), match.end(), match["string"]


def _scan_source(source: str, extension: str, options: set[str], events: set[str]) -> None:
    offset = 0
    for start, end, literal in _source_tokens(source, extension):
        if literal is None:
            options.update(_source_options(source[offset:start]))
            offset = end
            continue
        width = 3 if literal[:3] in ("'''", '"""') else 1
        value = literal[width:-width]
        if value and (literal[0] != "`" or extension == ".go" or "${" not in value):
            events.add(value)
    options.update(_source_options(source[offset:]))


def unreadable_claim_file(path: str) -> dict:
    return {
        "rule": "market-unreadable-file", "severity": "medium", "file": path, "line": 1,
        "message": f"Could not read `{path}` as UTF-8 for static claim checks.",
        "remediation": "Make the file readable as UTF-8 and rerun the audit.",
    }


def collect_source_claims(repo: Path) -> SourceClaims:
    options: set[str] = set()
    events: set[str] = set()
    findings: list[dict] = []
    for path in iter_source_files(repo, _SOURCE_EXTENSIONS, extra_ignored_dirs=_IGNORED_DIRS):
        if _TEST_FILE.search(path.stem.lower()) or path.stem.lower() == "conftest":
            continue
        try:
            if not path.is_file():
                findings.append(unreadable_claim_file(path.relative_to(repo).as_posix()))
                continue
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            findings.append(unreadable_claim_file(path.relative_to(repo).as_posix()))
            continue
        _scan_source(source, path.suffix.lower(), options, events)
    return SourceClaims(options, events, findings)


def documented_options(text: str) -> Iterator[tuple[int, str]]:
    for start, end in inline_code_ranges(text):
        width = len(text[start:end]) - len(text[start:end].lstrip("`"))
        value = text[start + width:end - width].strip(" ")
        if _is_long_option(value):
            yield start, value


def declared_event(line: str) -> Optional[str]:
    match = _EVENT_LABEL.fullmatch(line)
    if not match:
        return None
    value = match[1]
    if value.startswith("`") and value.endswith("`") and "`" not in value[1:-1]:
        return value[1:-1] or None
    if all(_option_char(char) or char in ":." for char in value):
        return value
    return None


def product_version(line: str) -> Optional[str]:
    line = normalize("NFC", line)
    label = _VERSION_LABEL.match(line)
    if not label:
        return None
    value = re.sub(r"[ \t]+#{1,6}$", "", line[label.end():]).strip()
    value = value.strip("*_").removesuffix(".").rstrip("*_").strip()
    if value and value[-1] == _VALUE_QUOTES.get(value[0]):
        value = value[1:-1]
    match = _VERSION_VALUE.fullmatch(value)
    return match[1] if match else None
