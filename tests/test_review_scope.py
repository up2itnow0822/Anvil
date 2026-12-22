"""Exercise the committed source handoff with real Git objects, ZIPs and MCP (REQ-008)."""
from __future__ import annotations

import hashlib
import http.client
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from server.engines.ship_engine import run_ship_tool
from server.mcp_http import create_http_server


ROOT = Path(__file__).resolve().parents[1]


class TestReviewScope(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state = self.root / "local state"

    def git(self, *args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True, timeout=10).strip()

    def commit(self) -> str:
        self.git("add", ".")
        self.git("-c", "user.name=Review", "-c", "user.email=review@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Record source")
        return self.git("rev-parse", "HEAD")

    def sample(self, algorithm: str = "sha1") -> dict[str, bytes]:
        self.git("init", "-q", "--object-format=" + algorithm)
        self.git("config", "core.autocrlf", "false")
        files = {"Main.lean": b"#eval 1\n", "lib/cli.ts": b"export {}\n",
                 "native file.c": b"int n;\n", "data/na\u00efve.bin": bytes(range(256)),
                 "README": b"release\n", ".hidden": b"tracked\n", "bin/run": b"echo ready\n"}
        for rel, body in files.items():
            path = self.repo / rel
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(body)
        (self.repo / "bin/run").chmod(0o755)
        self.commit()
        return files

    def scope(self, **options: object) -> dict:
        return run_ship_tool("review_scope", cwd=str(self.repo), data_dir=self.state, **options)

    def test_scope_and_verified_archive_from_sha256(self) -> None:
        files = self.sample("sha256")
        head = self.git("rev-parse", "HEAD")
        result = self.scope()
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["head_sha"], head)
        self.assertEqual(result["tree_sha"], self.git("rev-parse", "HEAD^{tree}"))
        self.assertEqual(result["object_format"], "sha256")
        self.assertEqual(result["tracked_entries"], len(files))
        self.assertEqual(result["external_clearance"], "not_evaluated")
        self.assertNotIn("archive", result)
        self.assertFalse(self.state.exists())
        for suffix in [".c", ".lean", ".ts"]:
            self.assertEqual(result["extensions"][suffix], 1)
        exported = self.scope(export_source=True)
        self.assertEqual(exported["status"], "ok", exported)
        archive = exported.pop("archive")
        self.assertEqual(exported, result)
        path = Path(archive["path"])
        self.assertIn(self.state, path.parents)
        self.assertEqual(archive["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(archive["bytes"], path.stat().st_size)
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        with zipfile.ZipFile(path) as source:
            self.assertEqual(source.comment, head.encode())
            self.assertEqual({e.filename: source.read(e) for e in source.infolist() if not e.is_dir()}, files)
            self.assertTrue((source.getinfo("bin/run").external_attr >> 16) & 0o111)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertFalse((self.state / "state.sqlite").exists())

    def test_reject_uncommitted_or_missing_source(self) -> None:
        self.assertEqual(self.scope(export_source=True)["status"], "error")
        self.sample()
        (self.repo / "README").write_bytes(b"uncommitted\n")
        for allow in (True, False):
            result = self.scope(export_source=True, require_clean_git=not allow)
            self.assertEqual(result["status"], "error", result)
            self.assertNotIn("archive", result)
        self.assertFalse(list(self.state.rglob("*.zip")))

    def test_never_export_a_filtered_or_transformed_subset(self) -> None:
        self.sample()
        (self.repo / "Main.lean").write_bytes(b"version $Format:%H$\n")
        for attribute in ("export-ignore", "export-subst", "text eol=crlf"):
            with self.subTest(attribute=attribute):
                (self.repo / ".gitattributes").write_text("Main.lean " + attribute + "\n", encoding="utf-8")
                self.commit()
                self.assertEqual(self.scope()["status"], "ok")
                rejected = self.scope(export_source=True)
                self.assertEqual(rejected["status"], "error", rejected)
                self.assertNotIn("archive", rejected)
                self.assertFalse(list(self.state.rglob("*.zip")))

    def test_unexpanded_links_are_counted_and_refused_for_export(self) -> None:
        self.sample()
        (self.repo / "link").symlink_to("Main.lean")
        self.git("update-index", "--add", "--cacheinfo", "160000", self.git("rev-parse", "HEAD"), "dependency")
        self.git("add", "link")
        self.git("-c", "user.name=Review", "-c", "user.email=review@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Record links")
        (self.repo / "dependency").mkdir()
        self.assertEqual(self.git("status", "--porcelain"), "")
        scope = self.scope()
        self.assertEqual((scope["symlinks"], scope["gitlinks"]), (1, 1))
        result = self.scope(export_source=True)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("gitlink", result["error"])
        self.assertNotIn("archive", result)

    def test_cli_export_requires_external_state_and_reports_digest(self) -> None:
        self.sample()
        args = [sys.executable, "-m", "server.cli", "ship", "review_scope", "--export-source",
                "--cwd", str(self.repo), "--data-dir"]
        bad = subprocess.run([*args, str(self.repo / "state")], cwd=ROOT, capture_output=True, timeout=15)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("outside", json.loads(bad.stdout)["error"])
        good = json.loads(subprocess.check_output([*args, str(self.state)], cwd=ROOT, timeout=15))
        self.assertEqual(good["status"], "ok", good)
        self.assertTrue(Path(good["archive"]["path"]).is_file())

    def test_export_with_ambiguous_separator_leaves_no_archive(self) -> None:
        self.sample()
        (self.repo / "lib\\cli.ts").write_bytes(b"other\n")
        self.commit()
        result = self.scope(export_source=True)
        self.assertEqual(result["status"], "error", result)
        self.assertFalse(list(self.state.rglob("*.zip")))

    def _add_ambiguous_name(self, name: str) -> None:
        self.sample()
        # Index a second spelling even on a case-insensitive host.
        blob = self.git("rev-parse", "HEAD:README")
        self.git("update-index", "--add", "--cacheinfo", "100644", blob, name)
        self.git("update-index", "--skip-worktree", name)
        self.git("-c", "user.name=Review", "-c", "user.email=review@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Conflicting directory name")
        self.assertEqual(self.git("status", "--porcelain"), "")
        result = self.scope(export_source=True)
        self.assertEqual(result["status"], "error", result)
        self.assertIn("ambiguous", result["error"])

    def test_compact_scope_through_cli_stdio_and_http(self) -> None:
        self.sample()
        for n in range(220):
            (self.repo / f"entry-{n}.suffix{n}").touch()
        self.commit()
        expected = self.scope()
        self.assertEqual(expected["object_format"], "sha1")
        self.assertEqual(sum(expected["extensions"].values()) + expected["other_entries"], 227)
        self.assertLess(len(json.dumps(expected, indent=2)), 5800)
        command = [sys.executable, "-m", "server.cli", "--data-dir", str(self.state),
                   "--cwd", str(self.repo), "ship", "review_scope"]
        actual = subprocess.check_output(command, cwd=ROOT, timeout=15)
        self.assertEqual(json.loads(actual), expected)
        request = {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
                   "params": {"name": "anvil_ship", "arguments": {"action": "review_scope", "cwd": str(self.repo)}}}
        frame = json.dumps(request).encode()
        response = subprocess.check_output(
            [sys.executable, "-m", "server.mcp_server", "--data-dir", str(self.state)],
            input=frame + b"\n", cwd=ROOT, timeout=15,
        )
        self.assertEqual(json.loads(response)["result"]["structuredContent"], expected)
        server = create_http_server(port=0, data_dir=str(self.state), auth_token="local-test")
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        self.addCleanup(client.close)
        client.request("POST", "/mcp", body=frame, headers={"Authorization": "Bearer local-test",
                                                          "Content-Type": "application/json"})
        self.assertEqual(json.loads(client.getresponse().read())["result"]["structuredContent"], expected)
        self.assertFalse(list(self.state.iterdir()))

    def test_case_insensitive_directory_collision(self) -> None:
        self._add_ambiguous_name("LIB")

    def test_distinct_directories_must_stay_distinct_on_extraction(self) -> None:
        self._add_ambiguous_name("LIB/other.ts")
