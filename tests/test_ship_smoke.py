"""Verify committed clean-room smoke and fail-closed preparation (REQ-012)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from server.engines.committed_source import _windows_reserved
from server.engines.ship_engine import run_ship_tool


class TestShipSmoke(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.data = self.root / "state"

    def git(self, *args: str, stdin: bytes | None = None) -> str:
        result = subprocess.run(["git", *args], cwd=self.repo, input=stdin, capture_output=True, check=True, timeout=10)
        return result.stdout.decode("utf-8").strip()

    def init(self, object_format: str = "sha1") -> None:
        self.git("init", "-q", f"--object-format={object_format}")
        self.git("config", "core.autocrlf", "false")

    def write(self, name: str, contents: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents.encode("utf-8"))

    def commit_index(self) -> None:
        self.git("-c", "user.name=Anvil Smoke", "-c", "user.email=smoke@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-m", "Prepare candidate")

    def commit(self) -> None:
        self.git("add", "-A")
        self.commit_index()

    def smoke(self, *command: str) -> dict:
        options = {"smoke_command": list(command)} if command else {}
        return run_ship_tool("clean_room_smoke", cwd=str(self.repo), data_dir=self.data, **options)

    def test_ignored_price_is_excluded_until_tracked_with_same_command(self) -> None:
        self.init("sha256")
        self.write(".gitignore", ".price\n")
        self.write("app.py", "from pathlib import Path\nprint(Path('.price').read_text())\n")
        self.write(".price", "400")
        self.commit()
        command = [sys.executable, "app.py"]
        missing = self.smoke(*command)
        self.assertEqual((missing["status"], missing["source_scope"]), ("fail", "git_head"), missing)
        self.assertIn(".price", missing["stderr_tail"])
        self.assertEqual(missing["command"], command)
        inventory = run_ship_tool("review_scope", cwd=str(self.repo), data_dir=self.data)
        self.assertEqual(inventory["status"], "ok", inventory)
        for key in ("head_sha", "tree_sha", "object_format"):
            self.assertEqual(missing[key], inventory[key])
        self.assertEqual(len(missing["head_sha"]), 64)
        self.assertFalse(self.data.exists())

        self.git("add", "-f", ".price")
        self.commit_index()
        complete = self.smoke(*command)
        self.assertEqual((complete["status"], complete["stdout_tail"].strip()), ("pass", "400"), complete)
        self.assertEqual(complete["tree_sha"], self.git("rev-parse", "HEAD^{tree}"))
        self.assertNotEqual(complete["tree_sha"], missing["tree_sha"])

    def test_exact_head_includes_tracked_uat_and_executable_modes_on_dirty_checkout(self) -> None:
        self.init()
        self.write(".gitattributes", "uat/evidence.txt export-ignore\nbin/tool export-subst\n")
        self.write("uat/evidence.txt", "committed\n")
        self.write("bin/tool", "#!/bin/sh\nprintf '%s\\n' '$Format:%H$'\n")
        self.git("add", "-A")
        self.git("update-index", "--chmod=+x", "bin/tool")
        self.commit_index()
        (self.repo / "bin/tool").chmod(0o644)
        self.write("uat/evidence.txt", "staged\n")
        self.git("add", "uat/evidence.txt")
        self.write("uat/evidence.txt", "worktree\n")
        self.write("uat/new-record", "untracked\n")
        before = self.git("status", "--porcelain")

        probe = """\
import json
import os
from pathlib import Path

evidence = Path('uat/evidence.txt')
tool = Path('bin/tool')
assert evidence.read_bytes() == b'committed\\n'
assert b'$Format:%H$' in tool.read_bytes()
assert os.name == 'nt' or tool.stat().st_mode & 0o111
assert not Path('uat/new-record').exists()
assert not Path('.git').exists()
print(json.dumps([str(Path.cwd()), os.environ['HOME']]))
"""
        result = self.smoke(sys.executable, "-c", probe)
        self.assertEqual(result["status"], "pass", result)
        self.assertIn("committed Git HEAD", result["summary"])
        self.assertEqual(result["head_sha"], self.git("rev-parse", "HEAD"))
        self.assertEqual(len(result["tree_sha"]), 40)
        for path in json.loads(result["stdout_tail"]):
            self.assertFalse(Path(path).exists())
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual((self.repo / "uat/evidence.txt").read_text(), "worktree\n")
        self.assertFalse(list(self.root.rglob("*.zip")))
        self.assertFalse(self.data.exists())

    def test_unborn_and_broken_git_metadata_prevent_directory_fallback(self) -> None:
        self.init()
        self.write("app.py", "print('directory candidate')\n")
        result = self.smoke(sys.executable, "app.py")
        self.assertEqual(result["status"], "error", result)
        self.assertIn("initial commit", result["error"])
        self.assertNotIn("command", result)

        # A broken linked worktree marker still indicates Git intended to own the candidate.
        original = self.repo / ".git"
        original.rename(self.root / "git-metadata")
        original.write_text("gitdir: unavailable\n", encoding="utf-8")
        broken = self.smoke(sys.executable, "app.py")
        self.assertEqual(broken["status"], "error", broken)
        self.assertNotIn("command", broken)

    def test_missing_local_object_prevents_command_execution(self) -> None:
        self.init()
        self.write("app.py", "print('candidate')\n")
        self.commit()
        self.assertEqual(self.smoke(sys.executable, "app.py")["status"], "pass")
        tree = self.git("rev-parse", "HEAD^{tree}")
        for oid in (self.git("rev-parse", "HEAD:app.py"), tree):
            with self.subTest(missing=oid):
                obj = self.repo / ".git" / "objects" / oid[:2] / oid[2:]
                original = obj.read_bytes()
                obj.unlink()
                result = self.smoke(sys.executable, "app.py")
                self.assertEqual(result["status"], "error", result)
                self.assertIn("local", result["error"])
                self.assertNotIn("command", result)
                obj.write_bytes(original)

    def test_committed_empty_tree_is_materialized(self) -> None:
        self.init()
        self.write("app.py", "from pathlib import Path\nassert Path('empty').is_dir()\n")
        self.commit()
        head = self.git("rev-parse", "HEAD")
        files = self.git("ls-tree", head)
        empty_tree = self.git("mktree", stdin=b"")
        tree = self.git("mktree", stdin=f"{files}\n040000 tree {empty_tree}\tempty\n".encode())
        commit = self.git("-c", "user.name=Anvil Smoke", "-c", "user.email=smoke@example.invalid",
                          "commit-tree", tree, "-p", head, "-m", "Record an empty tree")
        self.git("update-ref", "HEAD", commit, head)
        self.assertFalse((self.repo / "empty").exists())
        result = self.smoke(sys.executable, "app.py")
        self.assertEqual((result["status"], result["tree_sha"]), ("pass", tree), result)

    def test_unsupported_tree_entries_prevent_command_execution(self) -> None:
        self.init()
        self.write("app.py", "print('candidate')\n")
        self.commit()
        head = self.git("rev-parse", "HEAD")
        blob = self.git("rev-parse", "HEAD:app.py")
        entries = [("120000", blob, "link"), ("160000", head, "dependency")]
        for mode, oid, name in entries:
            with self.subTest(mode=mode):
                self.git("update-index", "--add", "--cacheinfo", mode, oid, name)
                self.commit_index()
                result = self.smoke(sys.executable, "app.py")
                self.assertEqual(result["status"], "error", result)
                self.assertIn("regular files", result["error"])
                self.assertNotIn("command", result)
                self.git("update-index", "--force-remove", name)
                self.commit_index()
                self.assertEqual(self.smoke(sys.executable, "app.py")["status"], "pass")

    def test_unittest_default_requires_a_test_that_actually_runs(self) -> None:
        self.init()
        self.write("tests/README", "Test directory\n")
        self.commit()
        self.write("tests/test_sample.py", "import unittest\n\nclass Sample(unittest.TestCase):\n"
                   "    def test_passes(self):\n        self.assertEqual(1 + 1, 2)\n")
        empty = self.smoke()
        self.assertEqual(empty["status"], "fail", empty)
        self.assertIn("zero non-skipped tests", empty["stderr_tail"])
        self.commit()
        full = self.smoke()
        self.assertEqual(full["status"], "pass", full)
        self.assertIn("Ran 1 test", full["stderr_tail"])

    def test_unittest_rejects_skipped_methods_but_honors_explicit_exit_codes(self) -> None:
        self.init()
        path = "tests/test_skips.py"
        skipped = """\
import unittest

class Cases(unittest.TestCase):
    @unittest.skip("decorated")
    def test_decorated(self):
        self.fail("a skipped test must not run")

    def test_runtime(self):
        self.skipTest("runtime")
"""
        self.write(path, skipped)
        self.commit()
        result = self.smoke()
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("zero non-skipped tests", result["stderr_tail"])

        command = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
        explicit = self.smoke(*command)
        self.assertEqual((explicit["status"], explicit["command"]), ("pass", command), explicit)

        self.write(path, skipped + "\n    def test_covered(self):\n        self.assertEqual(1 + 1, 2)\n")
        self.commit()
        mixed = self.smoke()
        self.assertEqual(mixed["status"], "pass", mixed)

    def test_unittest_credits_only_successful_subtests_in_a_mixed_case(self) -> None:
        self.init()
        path = "tests/test_subtests.py"
        fixture = """\
import unittest

class Cases(unittest.TestCase):
    def test_mixed(self):
        with self.subTest(case="unavailable"):
            self.skipTest("unavailable")
        with self.subTest(case="available"):
            self.skipTest("also unavailable")
"""
        outcomes = (
            ('self.skipTest("also unavailable")', "fail", "zero non-skipped tests"),
            ("self.assertEqual(1 + 1, 2)", "pass", "skipped=1"),
            ('self.fail("intentional failure")', "fail", "intentional failure"),
        )
        for action, status, detail in outcomes:
            with self.subTest(status=status, action=action):
                self.write(path, fixture.replace('self.skipTest("also unavailable")', action))
                self.commit()
                result = self.smoke()
                self.assertEqual(result["status"], status, result)
                self.assertIn(detail, result["stderr_tail"])

    def test_python_manifest_precedes_package_manifest(self) -> None:
        self.init()
        self.write("pyproject.toml", '[project]\nname = "smoke-fixture"\n')
        self.write("package.json", '{"private": true}')
        self.write("tests/test_bundle.py", "import unittest\n\nclass Cases(unittest.TestCase):\n"
                   "    def test_covered(self):\n        self.assertTrue(True)\n")
        self.commit()
        result = self.smoke()
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["command"][:2], ["python3", "-c"])

    @unittest.skipUnless(Path("/bin/sh").is_file(), "Anvil installer smoke needs its declared shell")
    def test_anvil_manifest_selects_its_installer_contract(self) -> None:
        self.init()
        self.write(".antigravity-plugin/plugin.json", '{"name": "anvil", "version": "1.4.0"}')
        self.write("pyproject.toml", '[project]\nname = "smoke-fixture"\n')
        self.write("package.json", '{"private": true}')
        self.write("scripts/install.sh", "#!/bin/sh\n"
                   'test "$*" = "--install --doctor --target antigravity" || exit 9\n'
                   "printf 'Anvil installer selected\\n'\n")
        self.commit()
        result = self.smoke()
        command = ["/bin/sh", "scripts/install.sh", "--install", "--doctor", "--target", "antigravity"]
        self.assertEqual((result["status"], result["command"]), ("pass", command), result)
        self.assertIn("Anvil installer selected", result["stdout_tail"])

    @unittest.skipUnless(shutil.which("npm") and shutil.which("node"), "optional npm smoke needs local npm and Node")
    def test_node_manifest_precedes_unmarked_tests_directory(self) -> None:
        self.init()
        self.write(".npmrc", "offline=true\nupdate-notifier=false\naudit=false\nfund=false\n")
        self.write("package.json", '{"private": true, "scripts": {"test": "node tests/check.js"}}')
        self.write("scripts/install.sh", "#!/bin/sh\ntouch unexpected-install\nexit 9\n")
        self.write("tests/check.js", 'throw new Error("npm smoke failure");\n')
        self.commit()
        failing = self.smoke()
        self.assertEqual((failing["status"], failing["command"]), ("fail", ["npm", "test"]), failing)
        self.assertIn("npm smoke failure", failing["stderr_tail"])

        self.write("tests/check.js", 'if (require("fs").existsSync("unexpected-install")) throw new Error("installer ran");\n'
                   'console.log("npm smoke success");\n')
        self.commit()
        passing = self.smoke()
        self.assertEqual((passing["status"], passing["command"]), ("pass", ["npm", "test"]), passing)
        self.assertIn("npm smoke success", passing["stdout_tail"])

    def test_windows_reserved_name_detection(self) -> None:
        for name in ("CON", "Con .txt", "CONIN$", "LPT\u00b2.txt", "a:b", "name.", "name ", "a?b", "a\x01b"):
            with self.subTest(reserved=name):
                self.assertTrue(_windows_reserved(name))
        for name in ("normal.txt", ".config", "COM10", "auxiliary"):
            with self.subTest(allowed=name):
                self.assertFalse(_windows_reserved(name))

    def test_explicit_directory_command_keeps_arguments_and_exit_semantics(self) -> None:
        self.write("input.txt", "directory candidate")
        probe = """\
import json
import sys
from pathlib import Path

assert Path('input.txt').read_text() == 'directory candidate'
print(json.dumps(sys.argv[1:]))
print('Ran 0 tests', file=sys.stderr)
"""
        command = [sys.executable, "-c", probe, "--help", "--", "two words"]
        result = self.smoke(*command)
        self.assertEqual((result["status"], result["source_scope"]), ("pass", "directory"), result)
        self.assertNotIn("head_sha", result)
        self.assertNotIn("tree_sha", result)
        self.assertEqual(result["command"], command)
        self.assertEqual(json.loads(result["stdout_tail"]), command[-3:])
