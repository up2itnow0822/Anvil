"""Exercise the market CLI's static public claim comparisons (REQ-023)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPINE = ".agents/product-marketing.md"


class MarketClaimsTests(unittest.TestCase):
    def setUp(self) -> None:
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.area = Path(area.name)
        self.repo = self.area / "product"
        self.repo.mkdir()
        self.readme("")

    def write(self, name: str, content: str) -> None:
        file = self.repo / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    def readme(self, claims: str) -> None:
        self.write("README.md", f"# Cuaderno\n\n{claims}\n\n```sh\ncuaderno\n```\n")

    def cli(self, action: str, status: str = "pass") -> dict:
        binary = ROOT / "bin" / "anvil"
        command = [str(binary)] if os.name == "posix" else [sys.executable, "-m", "server.cli"]
        result = subprocess.run(
            [*command, "--data-dir", str(self.area / "state"), "market", action, "--cwd", str(self.repo)],
            cwd=ROOT, env={**os.environ, "ANVIL_PYTHON": sys.executable}, capture_output=True,
            text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, int(status == "fail"), result.stdout + result.stderr)
        output = json.loads(result.stdout)
        if "_spilled_full_output" in output:
            output = json.loads(Path(output["_spilled_full_output"]).read_text(encoding="utf-8"))
        self.assertEqual(output["status"], status, output)
        return output

    def audit(self, status: str = "pass") -> dict:
        output = self.cli("audit", status)
        self.assertTrue(output["receipt_digest"], output)
        return output

    def test_options_match_complete_unicode_and_dotted_tokens(self) -> None:
        self.write("cuaderno.py", "raise RuntimeError('Do not execute scanned source')\n"
                   "options = ['--tamaño', '--XML', '--size', '--q̄', '--東京']\n# Old option '--Comment.Only'\n")
        self.write("launcher.mjs", "const start = '--Launch.mode=today';\n")
        self.write("cli.c", 'const char *flag = "--C-Mode";\n')
        self.write("tests/fixture.py", "flag = '--Fixture'\n")
        self.write("packages/my-cli/tests/fixture.mjs", "const flag = '--Nested.Fixture';\n")
        valid = ("--tamaño", "--XML", "--size", "--q̄", "--東京", "--Launch.mode", "--C-Mode")
        self.readme(" ".join(f"`{option}`" for option in valid) + " `--help` ``command `--example` ``")
        findings = self.audit()["findings"]
        self.assertEqual([(item["rule"], item["severity"]) for item in findings], [("check-generated-help", "low")])

        missing = ("--tamañoo", "--XM", "--xml", "--q", "--Launch", "--Launch.mod",
                   "--Fixture", "--Nested.Fixture", "--Comment.Only")
        self.readme("\n".join(f"Opción `{option}`" for option in missing))
        findings = self.audit("fail")["findings"]
        self.assertEqual([(item["rule"], item["line"]) for item in findings],
                         [("unverified-cli-flag", line) for line in range(3, 3 + len(missing))])
        for item, option in zip(findings, missing):
            self.assertIn(f"`{option}`", item["message"])

    def test_digit_leading_options_are_checked_when_removed_or_abbreviated(self) -> None:
        header = "import argparse\nparser = argparse.ArgumentParser(allow_abbrev=False)\n"
        source = header + "parser.add_argument('--3way-mode')\n"
        self.write("cli.py", source + "parser.add_argument('--3way')\n")
        self.readme("Use `--3way`.")
        self.assertEqual(self.audit()["findings"], [])

        for option, cli_source in (("--3wa", source + "parser.add_argument('--3way')\n"), ("--3way", source)):
            with self.subTest(option=option):
                self.write("cli.py", cli_source)
                self.readme(f"Use `{option}`.")
                findings = self.audit("fail")["findings"]
                self.assertEqual([item["rule"] for item in findings], ["unverified-cli-flag"])
                self.assertIn(f"`{option}`", findings[0]["message"])

    def test_events_require_whole_case_sensitive_quoted_literals(self) -> None:
        self.write("events.mjs", 'export const events = ["export_finished", `PAGO:enviado.東京`, "Completed payment"];\n'
                   'const example = "a string with \'quoted-only\' inside";\n'
                   '// Example name "comment-only"\n')
        self.write("events.cjs", "module.exports = ['pago-enviado'];\n")
        self.write("extras.lean", 'def topic : String := "pago_enviado"\n')
        self.write("ui.jsx", "const route = 'ui:loaded';\n")
        self.write("tests/events.py", "event = 'fixture-only'\n")
        valid = ("export_finished", "PAGO:enviado.東京", "Completed payment", "pago-enviado", "pago_enviado", "ui:loaded")
        self.write(SPINE, "\n".join(f"- event: `{name}`" for name in valid))
        self.assertEqual(self.audit()["findings"], [])

        missing = ("export", "finished", "PAGO:enviado", "pago:enviado.東京", "Completed", "quoted-only", "comment-only", "fixture-only")
        self.write(SPINE, "\n".join(f"- event: `{name}`" for name in missing))
        findings = self.audit("warn")["findings"]
        self.assertEqual([(item["rule"], item["line"]) for item in findings],
                         [("uninstrumented-analytics-event", line) for line in range(1, 1 + len(missing))])
        for item, name in zip(findings, missing):
            self.assertIn(f"`{name}`", item["message"])
            self.assertIn("literal", item["message"])

    def test_javascript_regex_quotes_do_not_swallow_following_event_literals(self) -> None:
        self.write("events.mjs", """const quotes = /["']/g; track("checkout.completed");
const value = total / track('division.right') / divisor;
const other = 4 / Number('division.numeric') / 2;
const after = "8" / track('division.string') / divisor;
const byProperty = sample.return / track('division.property') / divisor;
""")
        self.write(SPINE, "- event: checkout.completed\n- event: division.right\n"
                   "- event: division.numeric\n- event: division.string\n- event: division.property\n")
        self.assertEqual(self.audit()["findings"], [])

    def test_javascript_regex_content_is_not_a_quoted_event_literal(self) -> None:
        self.write("events.ts", r'''const search = /"checkout.completed"/;
const escaped = /\/[\/"']/g;
const found = /[/]"class-only"/;
const called = examples(/"call-only"/);
const url = /https:\/\/example.invalid\/"url-only"/;
function pattern() { return /* hint */ /"return-only"/; }
''')
        events = ("checkout.completed", "class-only", "call-only", "url-only", "return-only")
        self.write(SPINE, "\n".join(f"- event: {name}" for name in events))
        findings = self.audit("warn")["findings"]
        self.assertEqual([(item["rule"], item["line"]) for item in findings],
                         [("uninstrumented-analytics-event", line) for line in range(1, 1 + len(events))])

    def test_product_versions_preserve_release_and_build_metadata(self) -> None:
        self.write("package.json", '{"name": "cuaderno", "version": "1.2.0-rc.1+os.1"}')
        self.write("pyproject.toml", '[project]\ndynamic=["version"]\n')
        controls = [
            'Version `1.2.0-rc.1+os.1`', '- **Versión:** "1.2.0-rc.1+os.1"',
            "## _Version_: 'v1.2.0-rc.1+os.1'", 'Version **`1.2.0-rc.1+os.1`**',
            'Python version 3.14.0', '- **Dependency version:** `7.2.0`',
            '> Version 0.1.0 in an old announcement', 'Upgrade from version 1.1.0 to 1.2.0',
        ]
        self.readme("\n".join(controls))
        self.assertEqual(self.audit()["findings"], [])

        claims = [('Versión', '1.1.0'), ('Version', '1.2.0-rc.2+os.1'), ('Version', '1.2.0-rc.1+os.2'),
                  ('Version', '1.2.0'), ('Versión', '1.2.0+os.1')]
        self.readme("\n".join(f'- **{label}:** "{version}"' for label, version in claims))
        findings = self.audit("warn")["findings"]
        self.assertEqual([(item["rule"], item["line"]) for item in findings],
                         [("version-claim-drift", line) for line in range(3, 3 + len(claims))])
        for item, (_, version) in zip(findings, claims):
            self.assertIn(f"`{version}`", item["message"])

    def test_unreadable_source_does_not_supply_silent_evidence(self) -> None:
        (self.repo / "broken.py").write_bytes(b"\xff'--phantom'\n")
        self.readme("Use `--phantom`.")
        findings = self.audit("fail")["findings"]
        self.assertTrue(any(item["file"] == "broken.py" and "read" in item["message"].lower() for item in findings),
                        findings)
        self.assertTrue(any(item["rule"] == "unverified-cli-flag" for item in findings), findings)

    @unittest.skipUnless(os.name == "posix", "named pipes require POSIX")
    def test_nonregular_source_is_reported_without_opening_it(self) -> None:
        os.mkfifo(self.repo / "blocked.py")
        findings = self.audit("warn")["findings"]
        self.assertEqual([(item["rule"], item["file"]) for item in findings],
                         [("market-unreadable-file", "blocked.py")])

    def test_tilde_quickstart_and_punctuation_after_emphasized_version(self) -> None:
        self.write("README.md", "# Cuaderno\n\n**Version:** **1.1.0**.\n\n~~~sh\ncuaderno\n~~~\n")
        self.write("package.json", '{"name": "cuaderno", "version": "1.2.0"}')
        findings = self.audit("warn")["findings"]
        self.assertEqual([(item["rule"], item["line"]) for item in findings], [("version-claim-drift", 3)])

    def test_summary_and_new_template_leave_runtime_evidence_pending(self) -> None:
        self.readme("Processes 100 million invoices per second. Verified by [the benchmark](cuaderno.py).")
        self.write("cuaderno.py", "raise RuntimeError('Do not run this benchmark')\n")
        meta = ('<title>Cuaderno</title><meta name="description" content="Calendar">'
                '<meta property="og:title" content="Cuaderno"><script type="application/ld+json">{}</script>')
        self.write("index.html", meta)
        report = self.audit()
        self.assertEqual(report["html_pages_checked"], 1)
        summary = report["summary"].lower()
        for term in ("static", "1 html", "manual", "benchmark", "command", "event delivery", "install"):
            self.assertIn(term, summary)
        self.assertNotIn("doc(s) verified", summary)

        self.assertTrue(self.cli("init", "ok")["created"])
        template = (self.repo / SPINE).read_text(encoding="utf-8").lower()
        self.assertIn("pending", template)
        self.assertIn("smoke test", template)
        self.assertNotIn("path verified", template)
        self.assertNotIn("1.0.0", template)
        self.assertFalse(self.cli("init", "ok")["created"])


if __name__ == "__main__":
    unittest.main()
