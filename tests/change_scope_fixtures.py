"""Real Git fixtures, sizing assertions and an isolated planned-path access probe."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Optional

from server.state_db import classify_ceremony


TASK = "Update harbor watch notes"


def text_lines(count: int) -> str:
    return "".join(f"Watch observation {index:03d}\n" for index in range(count))


class ScopeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "harbor project"
        self.repo.mkdir()
        self.data = self.root / "state data"
        home = self.root / "home"
        home.mkdir()
        self.env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home),
                        PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        self.init_repo(self.repo)

    def classification(self, *, task: str = TASK, files: Optional[list[str]] = None,
                       estimate: Optional[int] = None) -> dict[str, Any]:
        return classify_ceremony(task, files, estimate, repo_root=self.repo)

    def cli(self, *args: str) -> dict[str, Any]:
        result = self.execute(sys.executable, "-B", "-m", "server.cli", "--data-dir", str(self.data),
                              "--cwd", str(self.repo), "state", "classify", *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def stdio(self, **arguments: Any) -> dict[str, Any]:
        requests = [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "change-scope-fixture", "version": "1"},
            }},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": {"name": "anvil_state", "arguments": {
                **arguments, "action": "classify", "cwd": str(self.repo), "task": TASK,
            }}},
        ]
        messages = "".join(json.dumps({"jsonrpc": "2.0", **request}) + "\n" for request in requests)
        result = self.execute(sys.executable, "-B", "-m", "server.mcp_server", "--data-dir", str(self.data),
                              input_text=messages)
        self.assertEqual(result.returncode, 0, result.stderr)
        _, reply = map(json.loads, result.stdout.splitlines())
        self.assertEqual(reply["id"], 2)
        self.assertIs(reply["result"]["isError"], False, reply)
        return reply["result"]["structuredContent"]

    def execute(self, *args: str, cwd: Optional[Path] = None,
                input_text: Optional[str] = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(args, cwd=cwd or self.repo, env=self.env, input=input_text,
                              capture_output=True, encoding="utf-8", timeout=15)

    def git(self, *args: str, cwd: Optional[Path] = None) -> str:
        result = self.execute("git", *args, cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def init_repo(self, repo: Path, algorithm: str = "sha1") -> None:
        result = self.execute("git", "init", "-q", "--template=", "--initial-branch=main",
                              f"--object-format={algorithm}", cwd=repo)
        if algorithm == "sha256" and result.returncode and (
            "unknown option" in result.stderr.lower() or "unknown hash algorithm" in result.stderr.lower()
        ):
            self.skipTest("This Git cannot initialize a SHA-256 repository")
        self.assertEqual(result.returncode, 0, result.stderr)
        for key, value in (("user.name", "Fixture Operator"), ("user.email", "fixture@example.invalid"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self.git("config", key, value, cwd=repo)

    def commit(self, subject: str = "Baseline") -> None:
        self.git("add", "-A")
        self.git("commit", "--allow-empty", "-qm", subject)

    def write(self, name: str, body: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body.encode("utf-8"))

    def prepare_link_move(self) -> None:
        self.git("config", "core.symlinks", "true")
        self.write("Guide", "Guide\n")
        try:
            (self.repo / "Old link").symlink_to("Guide")
        except (NotImplementedError, OSError):
            self.skipTest("This fixture cannot create a symbolic link")
        for n in range(6):
            self.write(f"Note {n}", "Old\n")
        self.commit()
        (self.repo / "Old link").rename(self.repo / "New link")
        for n in range(6):
            self.write(f"Note {n}", "Edited\n")

    def check_link_count(self, track: str, count: int) -> None:
        index = self.repo / ".git/index"
        before = index.read_bytes(), index.stat().st_mtime_ns
        objects = self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
        for estimate in (None, 12):
            with self.subTest(track=track, estimate=estimate):
                result = self.classification(estimate=estimate)
                self.assertEqual((result["track"], result["touched_file_count"]), (track, count), result)
                self.assertIs(result["estimate_complete"], estimate is not None, result)
                self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)
                self.assertEqual(self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)"), objects)

    def assert_scope(self, result: dict[str, Any], track: str, files: int, lines: int, *, complete: bool = True) -> None:
        self.assertEqual((result["track"], result["touched_file_count"], result["estimated_loc"]),
                         (track, files, lines), result)
        self.assertIs(result.get("estimate_complete"), complete, result)

    def assert_incomplete(self, result: dict[str, Any], reason: str) -> None:
        self.assertIn(result["track"], ("Standard", "Full"), result)
        self.assertIs(result.get("estimate_complete"), False, result)
        self.assertRegex(" ".join(result["reasons"]).casefold(), reason)


def monitor_plan_access(event: str, args: tuple[Any, ...]) -> None:
    if event == "subprocess.Popen":
        raise AssertionError("classifier attempted to run Git for a planning-list path")
    if event == "open" and isinstance(args[0], (str, bytes)):
        if os.path.realpath(os.fsdecode(args[0])) == sys.argv[1]:
            raise AssertionError("classifier attempted to read a planning-list path")


if __name__ == "__main__":
    sys.addaudithook(monitor_plan_access)
    print(json.dumps(classify_ceremony("Update notes", ["../Outside notes.txt"], repo_root=Path.cwd())))
