"""Find an editable static pyproject version without reserializing TOML."""
from __future__ import annotations

import datetime
import re
import sys
from typing import Dict, List, Optional, Tuple

if sys.version_info >= (3, 11):
    import tomllib
else:
    tomllib = None


Span = Tuple[int, int]
Key = Tuple[object, ...]
Entry = Tuple[int, object, Optional[Span]]
PROJECT = ("project",)
POETRY = ("tool", "poetry")
MAX_LENGTH = 4 * 1024 * 1024
BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
DECIMAL = r"[+-]?(?:0|[1-9](?:_?\d)*)"
FRACTION = r"\.\d(?:_?\d)*"
EXPONENT = r"[Ee][+-]?\d(?:_?\d)*"
NUMERIC = re.compile(
    rf"(?:{DECIMAL}(?:{FRACTION})?(?:{EXPONENT})?|"
    r"0x[0-9A-Fa-f](?:_?[0-9A-Fa-f])*|0o[0-7](?:_?[0-7])*|0b[01](?:_?[01])*|[+-]?(?:inf|nan))",
    re.ASCII,
)
DATE_TIME = re.compile(
    r"(?:(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})(?:(?:[Tt]| )(?P<clock>[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?)(?P<zone>[Zz]|[+-][0-9]{2}:[0-9]{2})?)?"
    r"|(?P<local>[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?))"
)
ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


class _Document:
    """A conservative TOML 1.0 reader for source locations and older Python."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.table: Key = ()
        self.names: Dict[Key, str] = {}
        self.array_members: Dict[Key, int] = {}
        self.entries: Dict[Key, Entry] = {}

    def _error(self, message: str) -> ValueError:
        line = self.text.count("\n", 0, self.pos) + 1
        return ValueError(f"{message} at TOML line {line}")

    def _at(self, value: str) -> bool:
        return self.text.startswith(value, self.pos)

    def _take(self, value: str) -> bool:
        if not self._at(value):
            return False
        self.pos += len(value)
        return True

    def _expect(self, value: str) -> None:
        if not self._take(value):
            raise self._error(f"expected {value!r}")

    def _spaces(self) -> None:
        while self.text[self.pos:self.pos + 1] in (" ", "\t"):
            self.pos += 1

    def _comment(self) -> None:
        self._spaces()
        if self._take("#"):
            end = self.text.find("\n", self.pos)
            self.pos = len(self.text) if end < 0 else end - int(self.text[end - 1] == "\r")

    def _new_line(self) -> bool:
        return self._take("\n") or self._take("\r\n")

    def _string(self, multiline_allowed: bool) -> Tuple[str, Optional[Span]]:
        quote = self.text[self.pos]
        multiline = self._at(quote * 3)
        if multiline and not multiline_allowed:
            raise self._error("multiline TOML keys are unsupported")
        self.pos += 3 if multiline else 1
        start = self.pos
        closing = quote * (3 if multiline else 1)
        if multiline:
            self._new_line()
        chars, escaped = self._string_body(quote, closing)
        if multiline:
            return "".join(chars) + self._trailing_quotes(quote), None
        return "".join(chars), (None if escaped else (start, self.pos - 1))

    def _string_body(self, quote: str, closing: str) -> Tuple[List[str], bool]:
        chars: List[str] = []
        escaped = False
        multiline = len(closing) == 3
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if self._take(closing):
                return chars, escaped
            if self._new_line():
                if not multiline:
                    raise self._error("unclosed TOML string")
                chars.append("\n")
            elif char == "\\" and quote == '"':
                chars.append(self._escape(multiline))
                escaped = True
            else:
                chars.append(char)
                self.pos += 1
        raise self._error("unclosed TOML string")

    def _trailing_quotes(self, quote: str) -> str:
        for length in (2, 1):
            if self._take(quote * length):
                return quote * length
        return ""

    def _escape(self, multiline: bool) -> str:
        self.pos += 1
        char = self.text[self.pos:self.pos + 1]
        if multiline and char in (" ", "\t", "\r", "\n"):
            self._spaces()
            if not self._new_line():
                raise self._error("invalid TOML line continuation")
            self._spaces()
            while self._new_line():
                self._spaces()
            return ""
        self.pos += 1
        if char in ESCAPES:
            return ESCAPES[char]
        if char not in ("u", "U"):
            raise self._error("invalid TOML string escape")
        width = 4 if char == "u" else 8
        digits = self.text[self.pos:self.pos + width]
        if len(digits) != width or re.fullmatch(r"[0-9A-Fa-f]+", digits) is None:
            raise self._error("invalid TOML Unicode escape")
        self.pos += width
        codepoint = int(digits, 16)
        if codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
            raise self._error("invalid TOML Unicode scalar")
        return chr(codepoint)

    def _key(self) -> Tuple[str, ...]:
        parts: List[str] = []
        while True:
            self._spaces()
            char = self.text[self.pos:self.pos + 1]
            if char in ("'", '"'):
                part, _ = self._string(multiline_allowed=False)
            else:
                match = BARE_KEY.match(self.text, self.pos)
                if match is None:
                    raise self._error("invalid TOML key")
                part = match.group()
                self.pos = match.end()
            parts.append(part)
            if len(parts) > 64:
                raise self._error("TOML key exceeds the depth limit")
            self._spaces()
            if not self._take("."):
                return tuple(parts)

    def _array(self, depth: int) -> List[object]:
        items: List[object] = []
        while True:
            self._comment()
            while self._new_line():
                self._comment()
            if self._take("]"):
                return items
            item, _ = self._value(depth)
            items.append(item)
            self._comment()
            while self._new_line():
                self._comment()
            if self._take("]"):
                return items
            self._expect(",")

    def _inline_table(self, depth: int) -> Dict[str, object]:
        result: Dict[str, object] = {}
        sealed: set[Key] = set()
        self._spaces()
        if self._take("}"):
            return result
        while True:
            key = self._key()
            self._expect("=")
            value, _ = self._value(depth)
            if any(key[:length] in sealed for length in range(1, len(key) + 1)):
                raise self._error("conflicting TOML inline key")
            sealed.add(key)
            node = result
            for part in key[:-1]:
                child = node.setdefault(part, {})
                if not isinstance(child, dict):
                    raise self._error("conflicting TOML inline key")
                node = child
            if key[-1] in node:
                raise self._error("duplicate TOML inline key")
            node[key[-1]] = value
            self._spaces()
            if self._take("}"):
                return result
            self._expect(",")

    def _scalar(self) -> object:
        date_time = DATE_TIME.match(self.text, self.pos)
        if date_time:
            self.pos = date_time.end()
            return _validate_date_time(date_time)
        start = self.pos
        delimiters = " \t\r\n,#]}"
        while self.pos < len(self.text) and self.text[self.pos] not in delimiters:
            self.pos += 1
        token = self.text[start:self.pos]
        if token in ("true", "false"):
            return token == "true"
        if not NUMERIC.fullmatch(token):
            raise self._error("invalid TOML value")
        return None  # Non-string scalars cannot name a static version.

    def _value(self, depth: int) -> Tuple[object, Optional[Span]]:
        if depth > 48:
            raise self._error("TOML value exceeds the depth limit")
        self._spaces()
        if self._at("'") or self._at('"'):
            return self._string(multiline_allowed=True)
        if self._take("["):
            return self._array(depth + 1), None
        if self._take("{"):
            return self._inline_table(depth + 1), None
        return self._scalar(), None

    def _define_dotted_prefixes(self, key: Key, table_length: int) -> None:
        for length in range(table_length + 1, len(key)):
            parent = key[:length]
            if self.names.get(parent) not in (None, "implicit", "dotted"):
                raise self._error("TOML dotted key conflicts with an existing table or value")
            self.names[parent] = "dotted"

    def _resolve_header(self, key: Tuple[str, ...]) -> Key:
        resolved: Key = ()
        for part in key[:-1]:
            resolved += (part,)
            kind = self.names.setdefault(resolved, "implicit")
            if kind == "value":
                raise self._error("TOML table conflicts with a value")
            if kind == "array":
                resolved += (self.array_members[resolved],)
        return resolved + (key[-1],)

    def _start_array_member(self, key: Key) -> None:
        current = self.names.get(key)
        if current not in (None, "array"):
            raise self._error("duplicate or conflicting TOML table")
        self.names[key] = "array"
        member = self.array_members.get(key, 0) + 1
        self.array_members[key] = member
        self.table = key + (member,)

    def _header(self) -> None:
        is_array = self._take("[")
        key = self._key()
        self._expect("]]" if is_array else "]")
        resolved = self._resolve_header(key)
        if is_array:
            self._start_array_member(resolved)
        elif self.names.get(resolved) in (None, "implicit"):
            self.names[resolved] = "table"
            self.table = resolved
        else:
            raise self._error("duplicate or conflicting TOML table")

    def _assignment(self) -> None:
        relative = self._key()
        self._expect("=")
        value, span = self._value(0)
        key = self.table + relative
        self._define_dotted_prefixes(key, len(self.table))
        if key in self.names:
            raise self._error("duplicate or conflicting TOML key")
        self.names[key] = "value"
        self.entries[key] = len(relative), value, span

    def parse(self) -> None:
        while self.pos < len(self.text):
            self._comment()
            if self.pos == len(self.text) or self._new_line():
                continue
            if self._take("["):
                self._header()
            else:
                self._assignment()
            self._comment()
            if self.pos < len(self.text) and not self._new_line():
                raise self._error("unexpected content after TOML statement")


def _validate_date_time(match: re.Match[str]) -> None:
    date, clock, zone, local = match.group("date", "clock", "zone", "local")
    if date and not clock:
        datetime.date.fromisoformat(date)
    else:
        time = clock or local
        hours, minutes, seconds = map(int, time.split(".", 1)[0].split(":"))
        datetime.time(hours, minutes, seconds)
        if date:
            datetime.date.fromisoformat(date)
        if zone and zone.lower() != "z":
            offset_hours, offset_minutes = map(int, zone[1:].split(":"))
            datetime.time(offset_hours, offset_minutes)


def _check_dynamic_version(document: _Document) -> None:
    key = PROJECT + ("dynamic",)
    if key not in document.names:
        return
    entry = document.entries.get(key)
    dynamic = entry[1] if entry else None
    if not isinstance(dynamic, list) or any(not isinstance(name, str) for name in dynamic):
        raise ValueError("[project].dynamic must be an array of strings")
    if "version" in dynamic:
        raise ValueError("[project].version is dynamic")


def _read_version(document: _Document, owner: Tuple[str, ...]) -> Span:
    label = ".".join(owner)
    if document.names.get(owner) != "table":
        raise ValueError(f"[{label}] requires an explicit TOML table for safe version editing")
    if owner == PROJECT:
        _check_dynamic_version(document)
    version = document.entries.get(owner + ("version",))
    if version is None:
        raise ValueError(f"[{label}] does not declare a static version")
    key_length, value, span = version
    if key_length != 1 or not isinstance(value, str) or span is None:
        raise ValueError(f"[{label}].version must be a plain single-line quoted string")
    return span


def _version_owner(document: _Document) -> Optional[Tuple[str, ...]]:
    tool_entry = document.entries.get(("tool",))
    tool = tool_entry[1] if tool_entry else None
    if isinstance(tool, dict) and "poetry" in tool:
        raise ValueError("[tool.poetry] requires an explicit TOML table for safe version editing")
    if PROJECT in document.names:
        if POETRY + ("version",) in document.names or document.names.get(POETRY) in ("value", "array"):
            raise ValueError("both [project] and [tool.poetry] may declare a version")
        return PROJECT
    if POETRY in document.names:
        package_mode = document.entries.get(POETRY + ("package-mode",))
        if package_mode and package_mode[1] is False and POETRY + ("version",) not in document.names:
            return None
        return POETRY
    return None


def _check_span(parsed: dict, owner: Tuple[str, ...], version: str) -> None:
    result = parsed
    for part in owner:
        result = result[part]
    if not isinstance(result, dict) or result.get("version") != version:
        raise ValueError("could not match the parsed TOML version to its source span")


def locate_version(text: str) -> Optional[Span]:
    """Return the character span inside the supported pyproject version's quotes."""
    if len(text) > MAX_LENGTH:
        raise ValueError("pyproject.toml exceeds the size limit")
    if CONTROL.search(text) or re.search(r"\r(?!\n)", text):
        raise ValueError("invalid TOML control character")
    parsed = tomllib.loads(text) if tomllib is not None else None
    document = _Document(text)
    document.parse()
    owner = _version_owner(document)
    if owner is None:
        return None
    span = _read_version(document, owner)
    if parsed is not None:
        _check_span(parsed, owner, text[slice(*span)])
    return span
