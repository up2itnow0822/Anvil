"""Verify local Markdown links and HTML metadata through the market audit (REQ-024)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from server.engines.market_audit import run_market_audit


METADATA = """<TITLE lang=en>Calendar &amp; notes</TITLE>
<META content='Monthly schedule' NAME = DESCRIPTION>
<meta CONTENT=Calendar property='OG:TITLE' />
<SCRIPT TYPE = 'Application/LD+JSON'>{}</SCRIPT>"""

METADATA_RULES = {
    "seo-missing-title": "medium",
    "seo-missing-meta-desc": "medium",
    "seo-missing-og": "low",
    "aeo-missing-jsonld": "low",
}


class MarketPagesTests(unittest.TestCase):
    def setUp(self) -> None:
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.repo = Path(area.name)
        self.write("README.md", "# Calendar\n\n```sh\ncalendar --help\n```\n")

    def write(self, name: str, content: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def audit(self) -> dict:
        return run_market_audit(cwd=str(self.repo), record_receipt=False)

    def test_local_link_syntax_and_line_numbers(self) -> None:
        guides = ("Guide (v2).md", "Guide(v2).md", "First copy.md", "real.md", "draft#2.md")
        for guide in guides:
            self.write(f"docs/{guide}", "# Guide\n")
        self.write("README.md", r"""# Calendar

[Encoded](docs/First%20copy.md?view=wide#intro)
[Balanced](docs/Guide(v2).md)
[Angle](<docs/Guide (v2).md>)
[Escaped](docs/Guide%20\(v2\).md)
[With title](docs/real.md "Install (quick)")
[With backticks in label: `calendar`](docs/real.md 'More')
[Hash in filename](docs/draft%232.md)
[Site root](/schedule) [External](//example.invalid/routes) [Scheme](git+ssh://example.invalid/repo)
[Fragment](#top) [Query](?view=wide)

```sh
calendar --help
```
""")
        self.write(".agents/product-marketing.md", "[Manual](../docs/real.md)\n")
        self.assertEqual(self.audit()["findings"], [])

        for guide in guides:
            (self.repo / "docs" / guide).unlink()
        report = self.audit()
        self.assertEqual(report["status"], "fail")
        self.assertEqual(
            {(row["rule"], row["severity"], row["file"], row["line"]) for row in report["findings"]},
            {("broken-doc-link", "high", "README.md", line) for line in range(3, 10)}
            | {("broken-doc-link", "high", ".agents/product-marketing.md", 1)},
        )

    def test_code_samples_do_not_hide_a_broken_link_on_the_same_or_later_line(self) -> None:
        self.write("README.md", """# Calendar

Use ``echo '` [sample](inline-only.md)'`` or read [the guide](real.md).

```markdown
[Sample](backtick-fence.md)
```
~~~markdown
[Sample](tilde-fence.md)
~~~
> ```markdown
> [Sample](quotefence.md)
> ```

> ~~~
> [Sample](unclosed-quote-fence.md)
""")
        self.write("real.md", "# Guide\n")
        self.assertEqual(self.audit()["findings"], [])

        (self.repo / "real.md").unlink()
        findings = self.audit()["findings"]
        self.assertEqual([(row["rule"], row["line"]) for row in findings], [("broken-doc-link", 3)])

    def test_scans_late_html_pages_and_accepts_attribute_and_optional_tag_variants(self) -> None:
        for index in range(12):
            self.write(f"site/page{index:02}.html", f"<!DOCTYPE HTML>\n{METADATA}\n<h1>Calendar</h1>")
        self.write("site/full.HTML", f"<html><head>{METADATA}</head><body>Calendar</body></html>")
        self.write("site/omitted.html", f"{METADATA}<h1>Calendar</h1>")
        passing = self.audit()
        self.assertEqual(passing["findings"], [])
        self.assertEqual(passing["html_pages_checked"], 14)

        self.write("site/page11.html", "<!doctype html><article>Calendar</article>")
        report = self.audit()
        self.assertEqual(report["status"], "warn")
        self.assertEqual(report["html_pages_checked"], 14)
        self.assertEqual({row["file"] for row in report["findings"]}, {"site/page11.html"})
        self.assertEqual({row["rule"]: row["severity"] for row in report["findings"]}, METADATA_RULES)

    def test_nested_list_and_quote_fences_keep_only_real_links_and_claims(self) -> None:
        samples = (
            "- > ```md\n  > [Example](sample.md) `--hidden`\n  > ```",
            "> - ```md\n>   [Example](sample.md) `--hidden`\n>   ```",
            "1. > - ```md\n   >   [Example](sample.md) `--hidden`\n   >   ```",
        )
        for sample in samples:
            with self.subTest(sample=sample):
                self.write("README.md", f"# Calendar\n\n{sample}\n\n[Guide](guide.md)\n")
                self.assertEqual(
                    [(row["rule"], row["line"]) for row in self.audit()["findings"]],
                    [("broken-doc-link", 7)],
                )
                self.write("guide.md", "# Guide\n")
                try:
                    self.assertEqual(self.audit()["findings"], [])
                finally:
                    (self.repo / "guide.md").unlink()

    def test_literal_html_blocks_keep_following_real_links_and_claims_visible(self) -> None:
        for tag in ("PRE", "script", "style", "textarea"):
            with self.subTest(tag=tag):
                wrap = "<code>" if tag == "PRE" else ""
                closing = "</code>" if wrap else ""
                self.write(
                    "README.md",
                    "# Calendar\n\n```sh\ncalendar --help\n```\n\n"
                    f"<{tag} class='demo'>{wrap}\n"
                    "[Example](sample.md) `--hidden`\n\n"
                    f"{closing}</{tag.lower()}>\n\n"
                    "[Guide](guide.md) `--visible`\n",
                )
                findings = self.audit()["findings"]
                self.assertEqual({(row["rule"], row["line"]) for row in findings},
                                 {("broken-doc-link", 12), ("unverified-cli-flag", 12)})

    def test_hidden_and_real_analytics_event_declarations(self) -> None:
        self.write(
            ".agents/product-marketing.md",
            "# Calendar\n\n- > ```md\n  > - event: hidden_fence\n  > ```\n\n"
            "<pre><code>\n- event: hidden_html\n</code></pre>\n\n"
            "- event: visible_event\n",
        )
        findings = self.audit()["findings"]
        self.assertEqual([(row["rule"], row["line"]) for row in findings],
                         [("uninstrumented-analytics-event", 11)])

    def test_literal_html_fence_does_not_satisfy_quickstart(self) -> None:
        self.write("README.md", "# Calendar\n\n<pre><code>\n```sh\ncalendar --help\n```\n</code></pre>\n")
        self.assertEqual(
            [row["rule"] for row in self.audit()["findings"]],
            ["readme-missing-quickstart"],
        )

    def test_inline_comment_cannot_cross_a_paragraph_boundary(self) -> None:
        self.write("guide.md", "# Guide\n")
        self.write(
            "README.md",
            "# Calendar\n\n```sh\ncalendar --help\n```\n\n"
            "Keep <!-- old paragraph `--shown`\n\n"
            "[Sample](sample.md)\n\n"
            "--> [Guide](guide.md)\n\n"
            "Keep <!-- same paragraph\n"
            "[Hidden](hidden-inline.md) `--hidden` --> [Guide](guide.md)\n\n"
            "<!-- standalone comment\n\n"
            "[Hidden](hidden-block.md) `--hidden`\n\n"
            "-->\n",
        )
        findings = self.audit()["findings"]
        self.assertEqual(
            {(row["rule"], row["line"]) for row in findings},
            {("broken-doc-link", 9), ("unverified-cli-flag", 7)},
        )

    def test_comment_openers_do_not_cross_quote_paragraphs_or_list_items(self) -> None:
        self.write(
            "README.md",
            "# Calendar\n\n```sh\ncalendar --help\n```\n\n"
            "> Keep <!-- old paragraph\n"
            ">\n"
            "> [Quote guide](quote-guide.md) -->\n\n"
            "- Keep <!-- old list item\n"
            "- [List guide](list-guide.md) -->\n",
        )
        self.assertEqual(
            [(row["rule"], row["line"]) for row in self.audit()["findings"]],
            [("broken-doc-link", 9), ("broken-doc-link", 12)],
        )

    def test_indented_code_keeps_adjacent_links_and_claims_visible(self) -> None:
        self.write("README.md", "# Calendar\n\n"
                   "[Before](before.md) uses `--before`.\n\n"
                   "    [Space sample](inside-space.md) `--inside-space`\n\n"
                   "\t[Tab sample](inside-tab.md) `--inside-tab`\n"
                   "[After](after.md) uses `--after`.\n")
        self.assertEqual(
            {(row["rule"], row["line"]) for row in self.audit()["findings"]},
            {("readme-missing-quickstart", 1)}
            | {(rule, line) for rule in ("broken-doc-link", "unverified-cli-flag") for line in (3, 8)},
        )

    def test_indentation_respects_paragraphs_and_list_content_columns(self) -> None:
        self.write("README.md", """# Calendar
    [Code after a heading](heading-sample.md)

Open paragraph
    [Paragraph continuation](paragraph.md)

    - [Indented sample, not a list item](indented-marker.md)

  - First list item

    [List paragraph](list-paragraph.md)

        [Code inside list](list-sample.md)
  -     [List begins with code](list-prefix-sample.md)

[Real end](real.md)

```sh
calendar --help
```
""")
        findings = self.audit()["findings"]
        self.assertEqual([(row["rule"], row["line"]) for row in findings],
                         [("broken-doc-link", line) for line in (5, 11, 16)])

    def test_list_fences_close_without_hiding_following_text(self) -> None:
        for prefix in ("- ", "1. "):
            with self.subTest(prefix=prefix):
                padding = " " * len(prefix)
                for closing in (f"{padding}```\n", "\n"):
                    with self.subTest(closing=closing):
                        self.write("README.md", "# Calendar\n\n"
                                   f"{prefix}```sh\n"
                                   f"{padding}[List code](list-fence.md) `--sample`\n"
                                   f"{closing}\n"
                                   "[Outside](outside.md)\n")
                        findings = self.audit()["findings"]
                        self.assertEqual([(row["rule"], row["line"]) for row in findings],
                                         [("broken-doc-link", 7)])

    def test_standalone_comment_and_indented_fence_examples_are_literal(self) -> None:
        self.write("README.md", """# Calendar

<!-- [Hidden single-line example](single-line-comment.md) `--single-line` -->
<!--
```md
[Hidden](comment.md) `--comment`
-->

    ```md
    [Indented example](indented.md) `--indented`
    ```

[Outside](outside.md)
""")
        self.assertEqual(
            {(row["rule"], row["line"]) for row in self.audit()["findings"]},
            {("readme-missing-quickstart", 1), ("broken-doc-link", 13)},
        )

    def test_inline_comments_hide_only_unpublished_links_and_options(self) -> None:
        self.write("README.md", """# Calendar

Example <!-- [old](hidden.md) `--hidden` --> [real](lost.md)
More <!--
[archived](archived.md)
--> `--after`

Show `<!--` before [another](lost2.md) and `--visible` then `-->`.

```sh
calendar
```
""")
        report = self.audit()
        self.assertEqual(
            [(row["rule"], row["line"]) for row in report["findings"]],
            [("broken-doc-link", 3), ("broken-doc-link", 8),
             ("unverified-cli-flag", 6), ("unverified-cli-flag", 8)],
        )

    def test_inert_and_empty_metadata_do_not_count(self) -> None:
        for markup in (
            f"<!-- {METADATA} -->",
            f"<script>const example = `{METADATA.split('<SCRIPT')[0]}`;</script>",
            f"<template>{METADATA}</template>",
            f"<noscript>{METADATA}</noscript>",
            "<title>&nbsp;</title><meta name=description content=' '>"
            "<meta property=og:title content=''><script type=application/ld+json> </script>",
        ):
            with self.subTest(markup=markup):
                self.write("page.html", f"<!doctype html><head>{markup}</head><body>{METADATA}</body>")
                report = self.audit()
                self.assertEqual({row["rule"]: row["severity"] for row in report["findings"]}, METADATA_RULES)

        self.write("page.html", f"<!doctype html><main>{METADATA}</main>")
        self.assertEqual({row["rule"]: row["severity"] for row in self.audit()["findings"]}, METADATA_RULES)

        self.write("page.html", f"<!doctype html><head>{METADATA}</head><body>Calendar</body>")
        self.assertEqual(self.audit()["findings"], [])

    def test_title_text_is_decoded_once_and_cannot_supply_metadata(self) -> None:
        literal = METADATA.replace("Calendar &amp; notes", "&amp;nbsp;")
        self.write("page.html", f"<!doctype html><head>{literal}</head>")
        self.assertEqual(self.audit()["findings"], [])
        self.write("page.html", "<!doctype html><head><title><meta name=description content=demo></title></head>")
        rules = {row["rule"] for row in self.audit()["findings"]}
        self.assertEqual(rules, set(METADATA_RULES) - {"seo-missing-title"})

    def test_fragments_and_ignored_files_are_out_of_scope(self) -> None:
        for name, content in (
            ("tests/fixture.html", "<!doctype html><body>Fixture"),
            ("uat/fixture.html", "<html><body>Fixture"),
            ("site/tests/fixture.html", "<html><body>Nested fixture"),
            ("site/node_modules/library/index.html", "<html><body>Package"),
            ("dist/index.html", "<html><body>Stale build"),
            ("site/partials/hero.html", "<section>Calendar</section>"),
            ("site/partials/icon.html", "<svg><title>Calendar</title></svg>"),
            ("site/partials/text.html", "<!-- <html> --> <code>&lt;html&gt;</code>"),
        ):
            self.write(name, content)
        report = self.audit()
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["html_pages_checked"], 0)

    def test_unreadable_html_reports_a_finding(self) -> None:
        (self.repo / "page.html").write_bytes(b"<!doctype html>\xff")
        report = self.audit()
        self.assertEqual(report["status"], "warn")
        self.assertEqual(report["html_pages_checked"], 0)
        self.assertEqual(
            [(row["rule"], row["file"], row["line"]) for row in report["findings"]],
            [("seo-unreadable-html", "page.html", 1)],
        )

        self.write("page.html", f"<!doctype html>{METADATA}")
        report = self.audit()
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["html_pages_checked"], 1)
