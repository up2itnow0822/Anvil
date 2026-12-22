"""Repo map navigation in real Git projects through CLI and stdio (REQ-016)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from server.engines.repo_map import run_repo_map

RUNTIME = Path(__file__).resolve().parent.parent


class TestRepoMap(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name).resolve() / "library"
        self.repo.mkdir()
        subprocess.run(["git", "init", "--quiet", str(self.repo)], check=True)
        files = {
            "AGENTS.md": "Library project.\n",
            "web/AGENTS.md": "Browser frontend.\n",
            "Library/Loans.lean": "def loanDays : Nat := 14\n",
            "Library/Policy.lean": (
                "public import Library.Loans\nimport External.Loans\n"
                "/- -- Example import only.\n/- Nested note. -/\nimport Other.Loans\n-/\n"
                "private def renewalDays := loanDays\n"
                "theorem Card.policyHolds : True := by trivial\n"
                "structure Card where\n  number : Nat\n"
                "inductive State where\n  | active\n"
            ),
            "Other/Loans.lean": "def loanDays : Nat := 9\n",
            ".lake/packages/External/Loans.lean": "def dependencyDays := 7\n",
            "nested/.lake/build/Generated.lean": "def generated := 1\n",
            "native/loans.h": "int loan_days(void);\n#define LIBRARY_DAYS 14\n",
            "native/internal/handles.h": "typedef struct HandleInternal Handle;\n",
            "native/loans.c": (
                '# include "loans.h"\n#include "internal/handles.h"\n'
                '#include <external.h>\n#include "missing.h"\n'
                '/*\n#include "external.h"\n*/\n'
                'static int\nloan_days(void)\n{ return LIBRARY_DAYS; }\n'
            ),
            "other/loans.h": "int wrong_loan_days(void);\n",
            "other/missing.h": "int wrong_missing(void);\n",
            "native/external.h": "int wrong_external(void);\n",
            "reports/__init__.py": "def make_report(): pass\n",
            "reports/calendar.py": "def days(): return 14\n",
            "reports/make_report.py": "def template(): pass\n",
            "reports/reminders.py": "from . import calendar\nfrom reports import make_report\n",
            "reports/jobs/__init__.py": "",
            "reports/jobs/daily.py": "from ..calendar import days\n",
            "generate.py": "import reports.calendar\nimport calendar\nfrom ledger.locale import message\n",
            "src/ledger/__init__.py": "",
            "src/ledger/locale.py": "def message(): return 'report'\n",
            "ledger_client.py": "from src.ledger import locale\nfrom reports import make_report\n",
            "helpers/calendar.py": "def wrong_days(): pass\n",
            "web/due.ts": (
                'import {days} from "./calendar.js";\n'
                'import "./setup";\nexport {rules} from "./policy";\n'
                'import {External} from "@example/calendar";\n'
                '/* require("./ignored") */\nexport const due = days;\n'
            ),
            "web/calendar.ts": "export const days = 14;\n",
            "web/setup.ts": "export function configure() {}\n",
            "web/setup.js": "export function configure() {}\n",
            "web/ignored.ts": "export const note = 'example';\n",
            "web/policy/index.ts": "export const rules = [];\n",
            "web/status.js": 'const calendar = require("./calendar");\n',
            "web/menu.ts": 'export {configure} from "./setup.js";\n',
            "web/menu.js": 'export {configure} from "./setup.js";\n',
            "kiosk/calendar.js": "export const days = 7;\n",
            "counter.go": "package library\nfunc Count() int { return 5 }\n",
            "display.rs": "pub fn display() {}\n",
            "daily.sh": 'run_report() { printf "done"; }\n',
        }
        for relative, content in files.items():
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    def _map(self, **kwargs) -> dict:
        return run_repo_map(cwd=str(self.repo / "web"), **kwargs)

    def test_lean_and_c_resolve_only_identified_local_files(self) -> None:
        result = self._map(max_files=100)
        rows = {row["file"]: row for row in result["map"]}
        self.assertEqual(rows["Library/Policy.lean"]["imports"], ["Library/Loans.lean"])
        self.assertCountEqual(rows["Library/Policy.lean"]["symbols"], [
            "renewalDays", "Card.policyHolds", "Card", "State",
        ])
        self.assertEqual(rows["native/loans.c"]["imports"], ["native/internal/handles.h", "native/loans.h"])
        self.assertIn("loan_days", rows["native/loans.c"]["symbols"])
        self.assertCountEqual(rows["native/loans.h"]["symbols"], ["LIBRARY_DAYS", "loan_days"])
        self.assertEqual(rows["native/internal/handles.h"]["symbols"], ["Handle"])
        self.assertNotIn(".lake/packages/External/Loans.lean", rows)
        self.assertNotIn("nested/.lake/build/Generated.lean", rows)
        self.assertEqual(result["total_source_files"], len(rows))

    def test_python_and_ecmascript_paths_avoid_unrelated_names(self) -> None:
        rows = {row["file"]: row for row in self._map(max_files=100)["map"]}
        self.assertEqual(rows["generate.py"]["imports"], ["reports/calendar.py", "src/ledger/locale.py"])
        self.assertEqual(rows["reports/reminders.py"]["imports"], ["reports/__init__.py", "reports/calendar.py"])
        self.assertEqual(rows["reports/jobs/daily.py"]["imports"], ["reports/calendar.py"])
        self.assertEqual(rows["ledger_client.py"]["imports"], ["reports/__init__.py", "src/ledger/locale.py"])
        self.assertEqual(rows["web/due.ts"]["imports"], ["web/calendar.ts", "web/policy/index.ts", "web/setup.ts"])
        self.assertEqual(rows["web/status.js"]["imports"], ["web/calendar.ts"])
        self.assertEqual(rows["web/menu.ts"]["imports"], ["web/setup.ts"])
        self.assertEqual(rows["web/menu.js"]["imports"], ["web/setup.js"])
        self.assertEqual(rows["kiosk/calendar.js"]["imports"], [])
        self.assertEqual(rows["counter.go"]["symbols"], ["Count"])
        self.assertEqual(rows["display.rs"]["symbols"], ["display"])
        self.assertEqual(rows["daily.sh"]["symbols"], ["run_report"])

    def test_typescript_declarations_and_same_line_exports(self) -> None:
        web = self.repo / "web"
        files = {
            "commutes.ts": (
                'import type /* route contract */ {Route} from "./contracts.js"; export {zone} from "./zone.js";\n'
                'export {rules} from "./policy"; export{stop}from"./stop.mjs";\n'
                'export {station} from "./station.cjs";\n'
                '// export {ignored} from "./ignored";\n'
                '/* export {ignored} from "./ignored"; */\n'
                'export const example = `; export {ignored} from "./ignored";`;\n'
                "export const command = '; export {ignored} from \"./ignored\";';\n"
            ),
            "routes.ts": (
                'import {line} from "./line"; import type {Route} from "./contracts";\n'
                'const name = "East"; import("./zone" + name);\n'
                'const options = { with: { phase: "compile" } };\n'
                'import("./line" /* local route */, options);\n'
                'import("./stop.mjs", options);\n'
            ),
            "routes.cjs": (
                'const name = "East"; require("./zone" + name);\n'
                'require("./line" /* local route */);\n'
            ),
            "contracts.d.ts": "export interface Route { delay: number }\n",
            "contracts.js": "export const route = [];\n",
            "zone.ts": 'export const zone = "central";\n',
            "zone.js": 'export const zone = "runtime";\n',
            "stop.d.mts": "export declare const stop: string;\n",
            "station.d.cts": "export declare const station: string;\n",
            "line.mts": "export const line = 3;\n",
            "line.cts": "export const line = 4;\n",
            "line.js": "export const line = 5;\n",
        }
        for relative, content in files.items():
            (web / relative).write_text(content, encoding="utf-8")

        rows = {row["file"]: row for row in self._map(focus="web/", max_files=100)["map"]}
        self.assertEqual(rows["web/commutes.ts"]["imports"], [
            "web/contracts.d.ts", "web/policy/index.ts", "web/station.d.cts", "web/stop.d.mts", "web/zone.ts",
        ])
        self.assertEqual(rows["web/contracts.d.ts"]["symbols"], ["Route"])
        self.assertEqual(rows["web/stop.d.mts"]["symbols"], ["stop"])
        self.assertEqual(rows["web/routes.ts"]["imports"], ["web/contracts.d.ts", "web/line.js", "web/stop.d.mts"])
        self.assertEqual(rows["web/routes.cjs"]["imports"], ["web/line.js"])

    def test_python_module_scope_binding_wins_over_same_named_submodule(self) -> None:
        reports = self.repo / "reports"
        (reports / "__init__.py").write_text(
            "value, label = (12, 'report')\n"
            "threshold: int = 10\n"
            "from .calendar import days as report_days\n"
            "from . import archive\n"
            "class Formatter: pass\n", encoding="utf-8",
        )
        for module in ("value", "label", "threshold", "report_days", "Formatter"):
            (reports / f"{module}.py").write_text("fallback = 0\n", encoding="utf-8")
        (reports / "archive.py").write_text("active = []\n", encoding="utf-8")
        (self.repo / "generate.py").write_text(
            "from reports import value, label, threshold, report_days, Formatter, archive\n"
            "from reports import calendar\n", encoding="utf-8",
        )
        rows = {row["file"]: row for row in self._map(max_files=100)["map"]}
        self.assertEqual(rows["generate.py"]["imports"], ["reports/__init__.py", "reports/calendar.py"])
        self.assertEqual(rows["reports/__init__.py"]["imports"], ["reports/archive.py", "reports/calendar.py"])

    def test_javascript_probes_local_runtime_files_before_source_fallbacks(self) -> None:
        web = self.repo / "web"
        files = {
            "board.cjs": (
                'require("./kit"); require("./board_helpers"); require("./report");'
                'require("./kit.mjs");'
            ),
            "board.js": 'const kit = require("./kit");',
            "kit.mjs": "export const kit = 'source';\n",
            "kit/index.js": "module.exports = 'index';\n",
            "board_helpers.js": "module.exports = 'file';\n",
            "board_helpers/index.js": "module.exports = 'directory';\n",
            "report/index.ts": "export const report = 'source';\n",
        }
        for relative, content in files.items():
            path = web / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

        rows = {row["file"]: row for row in self._map(max_files=100)["map"]}
        self.assertEqual(rows["web/board.cjs"]["imports"], [
            "web/board_helpers.js", "web/kit.mjs", "web/kit/index.js", "web/report/index.ts",
        ])
        self.assertEqual(rows["web/board.js"]["imports"], ["web/kit/index.js"])

    def test_focus_keeps_project_ranks_imports_and_hub_counts(self) -> None:
        full = self._map(max_files=100)
        rows = {row["file"]: row for row in full["map"]}
        self.assertEqual(full["dox_chain"], ["AGENTS.md", "web/AGENTS.md"])
        self.assertEqual(rows["web/due.ts"]["imports"], ["web/calendar.ts", "web/policy/index.ts", "web/setup.ts"])
        focused_importer = self._map(focus="DUE.TS")
        self.assertEqual(focused_importer["map"], [rows["web/due.ts"]])
        self.assertEqual(focused_importer["total_source_files"], 1)
        self.assertEqual(focused_importer["project_source_files"], len(rows))
        focused_hub = self._map(focus="web/calendar.ts")
        self.assertEqual(focused_hub["map"], [rows["web/calendar.ts"]])
        self.assertEqual(focused_hub["top_hubs"], [{"file": "web/calendar.ts", "dependents": 2}])
        no_matches = self._map(focus="missing-path")
        self.assertEqual(no_matches["map"], [])
        self.assertEqual(no_matches["total_source_files"], 0)

    def test_cli_and_stdio_agree_on_focused_source_links(self) -> None:
        cwd = str(self.repo / "web")
        args = {"cwd": cwd, "focus": ".lean", "max_files": 5}
        command = [sys.executable, "-m", "server.cli", "map", "--cwd", cwd, "--focus", ".lean", "--max-files", "5"]
        cli = json.loads(subprocess.check_output(command, cwd=RUNTIME, text=True, timeout=20))
        message = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "anvil_map", "arguments": args},
        }
        mcp = subprocess.check_output(
            [sys.executable, "-m", "server.mcp_server"],
            input=json.dumps(message) + "\n", cwd=RUNTIME, text=True, timeout=20,
        )
        response = json.loads(mcp)
        self.assertEqual(response["result"]["structuredContent"], cli)
        self.assertEqual(cli["total_source_files"], 3)
        self.assertEqual(cli["map"][0]["file"], "Library/Loans.lean")
        self.assertEqual(cli["top_hubs"], [{"file": "Library/Loans.lean", "dependents": 1}])


if __name__ == "__main__":
    unittest.main()
