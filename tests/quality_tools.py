"""Installed quality adapter checks (REQ-010). Requires real Node, Ruff, Biome, ESLint, tsc and Pyright."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = os.environ.get("ANVIL_BIN", str(Path(__file__).resolve().parents[1] / "bin/anvil"))


class QualityToolsTest(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory(prefix="anvil quality ")
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        self.repo = self.root / "ordinary project"
        self.repo.mkdir()
        self.local = self.repo / "node_modules/.bin"
        self.local.mkdir(parents=True)
        tools = self.root / "bin"
        tools.mkdir()
        for name in ("git", "node"):
            (tools / name).symlink_to(self.binary(name))
        self.env = {
            "HOME": str(self.root), "PATH": str(tools) + os.pathsep + os.defpath,
            "ANVIL_PYTHON": sys.executable, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "ANVIL_DATA_DIR": str(self.root / "state"), "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.git("init", "-q", "-b", "main")
        self.write("README.md", "# Example\n")
        self.git("add", ".")
        self.git("-c", "user.name=Quality", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Initial project")

    def binary(self, name: str) -> Path:
        binary = shutil.which(name)
        self.assertTrue(binary, f"Put the real {name} executable on PATH.")
        return Path(str(binary)).resolve()

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def commit(self, *paths: str) -> None:
        self.git("add", "--", *paths, "node_modules")
        self.git("-c", "user.name=Quality", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Working configuration")

    def write(self, name: str, contents: str) -> None:
        (self.repo / name).write_text(contents, encoding="utf-8")

    def use(self, name: str) -> None:
        (self.local / name).symlink_to(self.binary(name))

    def cli(self, *args: str) -> dict:
        proc = subprocess.run([CLI, *args], cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        self.assertTrue(proc.stdout, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, int(result["status"] == "fail"), proc.stdout)
        if "_spilled_full_output" in result:
            return json.loads(Path(result["_spilled_full_output"]).read_text(encoding="utf-8"))
        return result

    def quality(self) -> dict:
        return self.cli("quality", "--scope", "full")

    def test_locked_analyzers_with_repository_eslint_config(self) -> None:
        """REQ-029: The locked analyzers run together with Anvil's ESLint rules."""
        expected_files = {"ruff": 1, "pyright": 1, "biome": 2, "eslint": 2}
        for tool in expected_files:
            self.use(tool)
        config = Path(__file__).resolve().parents[1] / "eslint.config.mjs"
        shutil.copyfile(config, self.repo / config.name)
        self.write("invoice.py", "def total(price: int, quantity: int) -> int:\n    return price * quantity\n")
        self.write("invoice.mjs", 'console.log("Invoice total", 12);\n')
        self.commit(config.name, "invoice.py", "invoice.mjs")

        result = self.quality()
        self.assertEqual((result["scope"], result["status"]), ("full", "pass"), result)
        self.assertEqual(result["findings"], [])
        self.assertCountEqual(result["tier1_tools_merged"], expected_files.keys())
        for tool, count in expected_files.items():
            with self.subTest(tool=tool):
                run = result["tier1_runs"][tool]
                self.assertEqual(run["status"], "complete", run)
                self.assertEqual(run["submitted_files"], count, run)
                self.assertGreater(run["completed_batches"], 0, run)

        source = 'consol.log("Invoice total", 12);\n'
        self.write("invoice.mjs", source)
        result = self.quality()
        self.assertEqual(result["status"], "fail", result)
        self.assertIn(("invoice.mjs", "eslint:no-undef"), [(i["file"], i["rule"]) for i in result["findings"]])
        self.assertEqual((self.repo / "invoice.mjs").read_bytes(), source.encode("utf-8"))

    def test_ruff_late_file_and_fix_settings(self) -> None:
        self.use("ruff")
        for index in range(64):
            self.write(f"unit{index:02}.py", f"total = {index}\n")
        self.write("unit63.py", "import os\n")
        for setting in ("", "fix = true", "fix-only = true"):
            with self.subTest(setting=setting):
                self.write("ruff.toml", setting + "\n")
                result = self.quality()
                self.assertEqual((self.repo / "unit63.py").read_bytes(), b"import os\n")
                self.assertFalse((self.repo / ".ruff_cache").exists())
                self.assertEqual(result["status"], "warn", result)
                self.assertIn(("unit63.py", "ruff:F401"), [(i["file"], i["rule"]) for i in result["findings"]])

    def test_invalid_configuration_supersedes_pass_and_recovers(self) -> None:
        self.use("ruff")
        self.write("bill.py", "amount = 1\n")
        self.assertEqual(self.quality()["status"], "pass")
        self.write("ruff.toml", 'line-length = "incorrect"\n')
        bad = self.quality()
        self.assertEqual(bad["status"], "fail", bad)
        self.assertNotIn("ruff", bad["tier1_tools_merged"])
        self.assertEqual(bad["tier1_runs"]["ruff"]["status"], "incomplete")
        self.assertIn("ruff", bad["summary"])
        checks = self.cli("ship", "preflight")["checks"]
        self.assertFalse(next(c for c in checks if c["name"] == "head_receipt_quality")["pass"])
        self.write("ruff.toml", "line-length = 88\n")
        self.assertEqual(self.quality()["tier1_tools_merged"], ["ruff"])

    def test_late_ruff_failure_preserves_an_earlier_diagnostic(self) -> None:
        self.use("ruff")
        for index in range(279):
            self.write(f"unit{index:03}.py", f"total = {index}\n")
        (self.repo / "tail").mkdir()
        self.write("unit000.py", "import os\n")
        self.write("tail/last.py", "import re\n")
        result = self.quality()
        self.assertGreater(result["tier1_runs"]["ruff"]["completed_batches"], 1)
        self.assertEqual({d["file"] for d in result["findings"]}, {"unit000.py", "tail/last.py"})
        self.write("tail/ruff.toml", 'line-length = "incorrect"\n')
        result = self.quality()
        self.assertEqual(result["tier1_runs"]["ruff"]["status"], "incomplete")
        self.assertEqual(result["status"], "fail")
        self.assertIn("unit000.py", {d["file"] for d in result["findings"]})

    def test_config_only_diff_checks_the_whole_typescript_project(self) -> None:
        self.use("tsc")
        self.write("invoice.ts", "export const total = 3;\n")
        self.write("tsconfig.json", "{}\n")
        self.commit("tsconfig.json", "invoice.ts")
        self.write("tsconfig.json", '{"compilerOptions":{"unclearOption":true}}\n')
        result = self.cli("quality")
        self.assertEqual(result["scope"], "diff")
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("tsc:TS5023", {i["rule"] for i in result["findings"]})

    def test_config_only_diff_checks_affected_tools(self) -> None:
        for tool in ("ruff", "pyright", "biome", "eslint"):
            self.use(tool)
        self.write("bill.py", "total = 3\n")
        self.write("bill.js", "export const total = 3;\n")
        self.write("eslint.config.cjs", "module.exports = [{}];\n")
        self.commit("bill.py", "bill.js", "eslint.config.cjs")
        for tool, name, contents in (
            ("ruff", "ruff.toml", 'line-length = "invalid"'),
            ("pyright", "pyrightconfig.json", "{invalid"),
            ("biome", "biome.json", '{"unknownSetting":true}'),
            ("eslint", "eslint.config.cjs", "module.exports = {"),
        ):
            with self.subTest(tool=tool):
                path = self.repo / name
                original = path.read_bytes() if path.exists() else None
                try:
                    self.write(name, contents + "\n")
                    result = self.cli("quality")
                    self.assertEqual((result["scope"], result["status"]), ("diff", "fail"), result)
                    run = result["tier1_runs"][tool]
                    self.assertEqual(run["status"], "incomplete", result)
                    self.assertEqual(run["submitted_files"], 1 if tool in ("ruff", "pyright") else 2)
                finally:
                    if original is None:
                        path.unlink()
                    else:
                        path.write_bytes(original)

    def test_typescript_checks_javascript_and_module_extensions(self) -> None:
        self.use("tsc")
        for ext, source in (("js", '/** @type {number} */\nconst total = "three";'),
                            ("mts", 'const total: number = "three";'), ("cts", 'const total: number = "three";')):
            with self.subTest(ext=ext):
                name = "total." + ext
                self.write(name, source + "\n")
                self.write("tsconfig.json", json.dumps({
                    "compilerOptions": {"allowJs": True, "checkJs": True}, "files": [name],
                }))
                result = self.quality()
                self.assertEqual(result["status"], "fail", result)
                self.assertIn((name, "tsc:TS2322"), [(i["file"], i["rule"]) for i in result["findings"]])
                (self.repo / name).unlink()

    def test_solution_references_check_children_once_and_preserve_outputs(self) -> None:
        self.use("tsc")
        (self.repo / "app").mkdir()
        (self.repo / "app/lib").mkdir()
        self.write("tsconfig.json", '{ // workspace\n "files": [], "references": ['
                   '{"path": "app"}, {"path":"app/lib/billing.json"}]}\n')
        self.write("app/tsconfig.json", '{"files":[],"references":[{"path":"lib/billing.json"}]}\n')
        self.write("app/lib/billing.json", json.dumps({
            "compilerOptions": {"composite": True, "tsBuildInfoFile": "saved.tsbuildinfo",
                                "generateTrace": "trace", "generateCpuProfile": "profile"},
            "files": ["invoice.ts"],
        }))
        self.write("app/lib/saved.tsbuildinfo", "preserve this file\n")
        self.write("app/lib/invoice.ts", 'export const total: number = "three";\n')
        result = self.quality()
        self.assertEqual(result["status"], "fail", result)
        self.assertIn(("app/lib/invoice.ts", "tsc:TS2322"), [(i["file"], i["rule"]) for i in result["findings"]])
        self.write("app/lib/invoice.ts", "export const total: number = 3;\n")
        result = self.quality()
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["tier1_runs"]["tsc"]["completed_batches"], 3)
        self.assertEqual((self.repo / "app/lib/saved.tsbuildinfo").read_bytes(), b"preserve this file\n")
        self.assertEqual({p.name for p in (self.repo / "app/lib").iterdir()},
                         {"billing.json", "invoice.ts", "saved.tsbuildinfo"})

    def test_typescript_project_diagnostic_and_private_build_metadata(self) -> None:
        self.use("tsc")
        self.write("invoice.ts", "export const total: number = 3;\n")
        self.write("tsconfig.json", '{"files":["missing.ts"]}\n')
        result = self.quality()
        self.assertEqual(result["status"], "fail", result)
        issue = next(i for i in result["findings"] if i["rule"] == "tsc:TS6053")
        self.assertIsNone(issue["line"])
        self.write("base.json", '{"compilerOptions":{"composite":true,"generateTrace":"trace"}}\n')
        self.write("tsconfig.json", '{"extends":"./base.json","files":["invoice.ts"]}\n')
        before = set(self.repo.iterdir())
        self.assertEqual(self.quality()["status"], "pass")
        self.assertEqual(set(self.repo.iterdir()), before)
        self.write("invoice.ts", 'export const total: number = "three";\n')
        self.assertIn("tsc:TS2322", {i["rule"] for i in self.quality()["findings"]})

    def test_nested_project_without_root_configuration(self) -> None:
        self.use("tsc")
        (self.repo / "app").mkdir()
        self.write("app/tsconfig.json", '{"compilerOptions":{"noCheck":true}}\n')
        self.write("app/item.ts", 'export const price: number = "five";\n')
        result = self.quality()
        self.assertIn("tsc:TS2322", {i["rule"] for i in result["findings"]}, result)
        self.write("app/item.ts", "export const price: number = 5;\n")
        self.assertEqual(self.quality()["status"], "pass")

    def _referenced_app(self) -> None:
        self.use("tsc")
        for folder in ("lib", "app"):
            (self.repo / folder).mkdir()
        self.write("tsconfig.json", '{"files":[],"references":[{"path":"app"}]}\n')
        for name in ("lib", "app"):
            self.write(name + "/tsconfig.json", json.dumps({
                "compilerOptions": {"composite": True, "outDir": "out"},
                "references": [{"path": "../lib"}] if name == "app" else [],
            }))
        self.write("lib/price.ts", "export const price: number = 3;\n")
        self.write("app/invoice.ts", 'import {price} from "../lib/price";\nexport const total: number = price;\n')

    def test_missing_declarations_are_incomplete_until_build(self) -> None:
        self._referenced_app()
        result = self.quality()
        run = result["tier1_runs"]["tsc"]
        self.assertEqual(run["status"], "incomplete", result)
        self.assertIn("declaration", run["reason"].lower())
        self.assertIn("tsc:TS6305", {i["rule"] for i in result["findings"]})
        self.assertFalse(list(self.repo.rglob("*.tsbuildinfo")))
        self.assertFalse(list(self.repo.rglob("*.d.ts")))
        subprocess.run([self.local / "tsc", "--build"], cwd=self.repo, env=self.env,
                       check=True, capture_output=True, timeout=45)
        self.assertEqual(self.quality()["status"], "pass")

    def test_stale_declarations_do_not_hide_new_errors_in_dependents(self) -> None:
        self._referenced_app()
        build = [self.local / "tsc", "--build", "--pretty", "false"]
        subprocess.run(build, cwd=self.repo, env=self.env, check=True, capture_output=True, timeout=45)
        self.assertEqual(self.quality()["status"], "pass")
        self.write("lib/price.ts", 'export const price: string = "three";\n')
        before = {p: p.read_bytes() for p in self.repo.glob("*/out/*")}
        result = self.quality()
        self.assertEqual(result["status"], "fail", result)
        self.assertEqual(result["tier1_runs"]["tsc"]["status"], "incomplete")
        self.assertEqual(before, {p: p.read_bytes() for p in self.repo.glob("*/out/*")})
        failed = subprocess.run(build, cwd=self.repo, env=self.env, capture_output=True, timeout=45)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"TS2322", failed.stdout)

    def _late_error(self, tool: str, suffix: str, good: str, bad: str) -> dict:
        self.use(tool)
        for index in range(45):
            self.write(f"unit{index:02}.{suffix}", good)
        name = f"unit44.{suffix}"
        self.write(name, bad)
        result = self.quality()
        self.assertEqual(result["status"], "fail", result)
        self.assertIn(tool, result["tier1_tools_merged"])
        return next(f for f in result["findings"] if f["file"] == name and f["rule"].startswith(tool + ":"))

    def test_biome_string_path_and_line(self) -> None:
        issue = self._late_error("biome", "js", "export const x = 1;\n", "// line one\n// line two\nconst x=1;\n")
        self.assertIn("unused", issue["message"].lower())
        self.assertEqual(issue["line"], 3)

    def test_eslint_late_file(self) -> None:
        self.write("eslint.config.cjs", 'module.exports = [{rules: {"no-unused-vars": "error"}}];\n')
        issue = self._late_error("eslint", "js", "export const x = 1;\n", "const x = 1;\n")
        self.assertEqual(issue["rule"], "eslint:no-unused-vars")

    def test_pyright_late_file(self) -> None:
        issue = self._late_error("pyright", "py", "x: int = 1\n", 'x: int = "one"\n')
        self.assertEqual(issue["rule"], "pyright:reportAssignmentType")


if __name__ == "__main__":
    unittest.main()
