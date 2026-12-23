"""Read-only market checks for static HTML metadata."""
from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

from ..common import iter_source_files


_HEAD_TAGS = frozenset({
    "html", "head", "base", "link", "meta", "title", "style", "script", "noscript", "template",
})
_METADATA_RULES = (
    ("seo-missing-title", "medium", "Add a nonempty `<title>` to the page head."),
    ("seo-missing-meta-desc", "medium", "Add a meta description with nonempty content to the page head."),
    ("seo-missing-og", "low", "Add OpenGraph `og:title` with nonempty content to the page head."),
    ("aeo-missing-jsonld", "low", "Add a JSON-LD script with nonempty content to the page head."),
)


_TEXT_ELEMENTS = {"script", "style", "title", "textarea", "noscript", "xmp", "iframe", "noembed", "noframes"}
_ESCAPABLE = getattr(HTMLParser, "RCDATA_CONTENT_ELEMENTS", ())
_EXTRA_RAW_TEXT = _TEXT_ELEMENTS.difference(HTMLParser.CDATA_CONTENT_ELEMENTS, _ESCAPABLE)


class _PageMetadata(HTMLParser):

    def __init__(self) -> None:
        super().__init__()
        self.is_page = False
        self.present: set[str] = set()
        self._head_closed = False
        self._template_depth = 0
        self._text_tag = ""
        self._text_rule = ""
        self._has_text = False

    def handle_decl(self, decl: str) -> None:
        if not self._template_depth and not self._head_closed and decl.lower().split()[:2] == ["doctype", "html"]:
            self.is_page = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        # Earlier Python versions parse tags in title text as real markup.
        if tag in _EXTRA_RAW_TEXT:
            if not (self.get_starttag_text() or "").endswith("/>"):
                self.set_cdata_mode(tag)
        if tag == "template":
            self._template_depth += 1
        if self._template_depth or self._head_closed:
            return
        if tag in {"html", "head", "body", "title"}:
            self.is_page = True
        if tag not in _HEAD_TAGS:
            self._head_closed = True
            return

        if tag == "meta":
            self._check_meta(dict(attrs))
        if tag in _TEXT_ELEMENTS:
            self._text_tag = tag
            self._text_rule = self._content_rule(tag, dict(attrs))
            self._has_text = False

    def _check_meta(self, attrs: dict[str, Optional[str]]) -> None:
        if not (attrs.get("content") or "").strip():
            return
        if (attrs.get("name") or "").strip().lower() == "description":
            self.present.add("seo-missing-meta-desc")
        if (attrs.get("property") or "").strip().lower() == "og:title":
            self.present.add("seo-missing-og")

    @staticmethod
    def _content_rule(tag: str, attrs: dict[str, Optional[str]]) -> str:
        if tag == "title":
            return "seo-missing-title"
        if tag == "script" and (attrs.get("type") or "").strip().lower() == "application/ld+json":
            return "aeo-missing-jsonld"
        return ""

    def handle_endtag(self, tag: str) -> None:
        if self._template_depth:
            if tag == "template":
                self._template_depth -= 1
            return
        if tag in {"head", "body", "html"}:
            self._head_closed = True
        if tag == self._text_tag:
            if self._text_rule and self._has_text:
                self.present.add(self._text_rule)
            self._text_tag = ""

    def handle_data(self, data: str) -> None:
        if self._head_closed or self._template_depth:
            return
        if self._text_tag:
            content = unescape(data) if self._text_tag == "title" and "title" not in _ESCAPABLE else data
            self._has_text |= bool(content.strip())
        elif data.strip():
            self._head_closed = True


def _read_metadata(path: Path) -> _PageMetadata:
    if not path.is_file():
        raise OSError("expected a regular HTML file")
    parser = _PageMetadata()
    parser.feed(path.read_text(encoding="utf-8-sig"))
    parser.close()
    return parser


def audit_html_seo(repo: Path) -> tuple[list[dict], int]:
    """Inspect every eligible local HTML document, ignoring non-document fragments."""
    issues = []
    checked = 0
    for path in iter_source_files(repo, (".html", ".htm"), extra_ignored_dirs=("tests", "uat")):
        rel = path.relative_to(repo).as_posix()
        try:
            metadata = _read_metadata(path)
        except (OSError, UnicodeError, AssertionError):
            issues.append({
                "rule": "seo-unreadable-html",
                "severity": "medium",
                "file": rel,
                "line": 1,
                "message": "Could not inspect HTML metadata.",
                "remediation": "Ensure the file is readable HTML encoded as UTF-8.",
            })
            continue
        if not metadata.is_page:
            continue
        checked += 1
        for rule, severity, message in _METADATA_RULES:
            if rule not in metadata.present:
                issues.append({"rule": rule, "severity": severity, "file": rel, "line": 1, "message": message})
    return issues, checked
