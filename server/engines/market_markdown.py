"""Recognize Markdown examples and resolve repository-relative documentation links."""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path
from string import punctuation
from typing import Optional
from urllib.parse import unquote, urlsplit

_PUNCTUATION = re.escape(punctuation)
_ESCAPE = rf"\\[{_PUNCTUATION}]"
_ESCAPED = re.compile(_ESCAPE)
_PARAGRAPH_BREAK = r"\n[ \t]*\n"
_QUOTE_MARKER = re.compile(r" {0,3}> ?")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})([^\r\n]*)")
_HTML_BLOCK = re.compile(r" {0,3}<(pre|script|style|textarea)(?=[ >]|$)", re.IGNORECASE)
_LIST_MARKER = re.compile(r" {0,3}([-+*]|[0-9]{1,9}[.)])( +|$)")
_THEMATIC_BREAK = re.compile(r" {0,3}(?:(?:- *){3,}|(?:\* *){3,}|(?:_ *){3,})$")
_HEADING = re.compile(r" {0,3}#{1,6}(?: +|$)")
_SETEXT = re.compile(r" {0,3}(?:-+|=+) *$")
_TICKS = re.compile(rf"`+|{_PARAGRAPH_BREAK}")
_COMMENT_TOKEN = re.compile(r"<!--|-->")
_LINK_TOKEN = re.compile(rf"{_ESCAPE}|[\[\]]|{_PARAGRAPH_BREAK}")
_ANGLE_DESTINATION = re.compile(rf"<((?:{_ESCAPE}|\\(?![{_PUNCTUATION}])|[^\\<>\r\n])*)>")
_LINK_END = re.compile(r"""(?:\s+(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\)))?\s*\)""")
_NON_NEWLINE = re.compile(r"[^\r\n]")


def _continuation(line: str, containers: list[Optional[int]]) -> tuple[int, int]:
    """Consume list indentation and quote markers in their nesting order."""
    offset = 0
    for depth, width in enumerate(containers):
        if width is None:
            quote = _QUOTE_MARKER.match(line, offset)
            if not quote:
                return depth, offset
            offset = quote.end()
        elif line.startswith(" " * width, offset):
            offset += width
        elif line[offset:].strip():
            return depth, offset
        else:
            offset = len(line)
    return len(containers), offset


@dataclass(frozen=True)
class _LiteralBlock:
    fence: str = ""
    end_marker: str = ""

    def closes(self, body: str) -> bool:
        if self.end_marker:
            return self.end_marker in body.lower()
        marker = _FENCE.match(body)
        return bool(marker and marker[1].startswith(self.fence) and not marker[2].strip())


@dataclass
class _MarkdownBlocks:
    containers: list[Optional[int]] = field(default_factory=list)
    paragraph: bool = False
    literal: Optional[_LiteralBlock] = None
    has_fence: bool = False

    def _open_containers(self, line: str, offset: int) -> int:
        while not _THEMATIC_BREAK.match(line, offset):
            quote = _QUOTE_MARKER.match(line, offset)
            if quote:
                self.containers.append(None)
                self.paragraph = False
                offset = quote.end()
                continue
            item = _LIST_MARKER.match(line, offset)
            if not item:
                break
            if self.paragraph and not _interrupts_paragraph(line, item):
                break
            # A list item consumes up to four spaces of padding. Five or more
            # leave all but one space for the first child block.
            padding = len(item[2])
            column = item.end(1) + (padding if 1 <= padding <= 4 else 1)
            self.containers.append(column - offset)
            offset = column
            self.paragraph = False
        return offset

    def _block_starts(self, body: str) -> bool:
        if not body.strip():
            self.paragraph = False
            return False
        if body.startswith("    "):
            return not self.paragraph
        opening = _FENCE.match(body)
        if opening and (opening[1][0] == "~" or "`" not in opening[2]):
            self.literal = _LiteralBlock(fence=opening[1])
            self.has_fence = True
        else:
            end_marker = _html_end_marker(body)
            if not end_marker:
                self.paragraph = not _ends_paragraph(body, self.paragraph)
                return False
            if end_marker not in body.lower():
                self.literal = _LiteralBlock(end_marker=end_marker)
        self.paragraph = False
        return True

    def classify_line(self, line: str) -> tuple[bool, bool]:
        """Return whether to mask the line and whether it continues a paragraph."""
        expanded = line.rstrip("\r\n").expandtabs(4)
        matched, offset = _continuation(expanded, self.containers)
        if matched == len(self.containers):
            if self.literal:
                if self.literal.closes(expanded[offset:]):
                    self.literal = None
                return True, False
        else:
            del self.containers[matched:]
            self.literal = None
            self.paragraph = False
        body_start = self._open_containers(expanded, offset)
        was_paragraph = self.paragraph
        masked = self._block_starts(expanded[body_start:])
        return masked, was_paragraph and self.paragraph


def _html_end_marker(body: str) -> str:
    if body.lstrip(" ").startswith("<!--"):
        return "-->"
    opening = _HTML_BLOCK.match(body)
    return f"</{opening[1].lower()}>" if opening else ""


def _interrupts_paragraph(content: str, item: re.Match[str]) -> bool:
    marker = item[1]
    return bool(content[item.end():].strip()) and (len(marker) == 1 or marker[:-1] == "1")


def _ends_paragraph(body: str, in_paragraph: bool) -> bool:
    return bool(_HEADING.match(body) or _THEMATIC_BREAK.match(body) or (in_paragraph and _SETEXT.match(body)))


def mask_markdown_blocks(text: str) -> tuple[str, bool]:
    """Mask literal blocks at their original offsets and report fenced examples."""
    state = _MarkdownBlocks()
    chunks = []
    paragraph: list[str] = []
    for line in text.splitlines(keepends=True):
        masked, continued = state.classify_line(line)
        if paragraph and not continued:
            chunks.append(_without_inline_comments("".join(paragraph)))
            paragraph.clear()
        paragraph.append(_NON_NEWLINE.sub(" ", line) if masked else line)
    chunks.append(_without_inline_comments("".join(paragraph)))
    return "".join(chunks), state.has_fence


def _escaped_at(text: str, index: int) -> bool:
    start = index
    while start > 0 and text[start - 1] == "\\":
        start -= 1
    return (index - start) % 2 == 1


def inline_code_ranges(text: str) -> Iterator[tuple[int, int]]:
    """Yield non-overlapping spans including their backtick delimiters."""
    next_end: dict[int, int] = {}
    spans: dict[int, int] = {}
    for match in reversed(list(_TICKS.finditer(text))):
        if match[0][0] == "\n":
            next_end.clear()
            continue
        width = len(match[0])
        start = match.start() + _escaped_at(text, match.start())
        closing = next_end.get(match.end() - start)
        if closing is not None:
            spans[start] = closing
        next_end[width] = match.end()

    last_end = 0
    for start in reversed(spans):
        if start >= last_end:
            last_end = spans[start]
            yield start, last_end


def _inline_comment_ranges(text: str) -> Iterator[tuple[int, int]]:
    """Yield comment spans contained in a paragraph of prose."""
    spans = inline_code_ranges(text)
    code = next(spans, None)
    opening = None
    last_close = 0
    for token in _COMMENT_TOKEN.finditer(text):
        if token[0] == "-->":
            if opening is not None:
                last_close = token.end()
                yield opening, last_close
                opening = None
        elif opening is None and not _escaped_at(text, token.start()):
            while code and (code[1] <= token.start() or code[0] < last_close):
                code = next(spans, None)
            if not code or code[0] > token.start():
                opening = token.start()


def _without_inline_comments(text: str) -> str:
    if "<!--" not in text:
        return text
    return _mask_ranges(text, _inline_comment_ranges(text))


def _mask_ranges(text: str, ranges: Iterator[tuple[int, int]]) -> str:
    parts = []
    end = 0
    for start, closing in ranges:
        parts.extend((text[end:start], _NON_NEWLINE.sub(" ", text[start:closing])))
        end = closing
    parts.append(text[end:])
    return "".join(parts)


def _bare_destination_end(text: str, start: int) -> int:
    """Return the first character outside a bare destination, or -1."""
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\" and _ESCAPED.match(text, index):
            index += 2
            continue
        if char.isspace():
            break
        if char == ")":
            if not depth:
                break
            depth -= 1
        elif char == "(":
            depth += 1
        index += 1
    return -1 if depth else index


def _link_destination(text: str, start: int) -> Optional[tuple[str, int]]:
    while start < len(text) and text[start].isspace():
        start += 1
    if text.startswith("<", start):
        enclosed = _ANGLE_DESTINATION.match(text, start)
        if not enclosed:
            return None
        raw, end = enclosed[1], enclosed.end()
    else:
        end = _bare_destination_end(text, start)
        if end < 0:
            return None
        raw = text[start:end]
    closing = _LINK_END.match(text, end)
    if closing:
        return raw, closing.end()
    return None


def _inline_links(source: str) -> Iterator[tuple[int, str]]:
    visible = _mask_ranges(source, inline_code_ranges(source))
    labels: list[int] = []
    consumed = 0
    for token in _LINK_TOKEN.finditer(visible):
        if token.start() < consumed:
            continue
        char = token[0][0]
        if char == "\n":
            labels.clear()
        elif char == "[":
            labels.append(token.start())
        elif char == "]" and labels:
            label_start = labels.pop()
            if source.startswith("(", token.end()):
                target = _link_destination(source, token.end() + 1)
                if target is not None:
                    raw, consumed = target
                    yield label_start, raw


def _local_destination(raw: str) -> str:
    target = unescape(_ESCAPED.sub(lambda match: match[0][1], raw))
    try:
        url = urlsplit(target)
    except ValueError:
        return ""
    path = unquote(url.path)
    if url.scheme or url.netloc or path.startswith(("/", "\\")):
        return ""
    return path


def _link_exists(repo: Path, parent: Path, target: str) -> bool:
    try:
        resolved = (parent / target).resolve()
        return resolved.is_relative_to(repo) and resolved.exists()
    except (OSError, RuntimeError, ValueError):
        return False


def check_markdown_links(repo: Path, doc_path: Path, text: str) -> list[dict]:
    """Check repository-relative destinations in Markdown with literal blocks masked."""
    issues = []
    rel_doc = doc_path.relative_to(repo).as_posix()
    for offset, raw in _inline_links(text):
        target = _local_destination(raw)
        if not target or _link_exists(repo, doc_path.parent, target):
            continue
        issues.append({
            "rule": "broken-doc-link",
            "severity": "high",
            "file": rel_doc,
            "line": text.count("\n", 0, offset) + 1,
            "message": f"Broken relative link `{raw}` in `{rel_doc}`.",
            "remediation": "Fix the link target or create the referenced file within the repository.",
        })
    return issues
