"""Zero-mock lifecycle hook protojson contract, minimal-PATH, <25ms latency, Cursor, and doom-loop tests (REQ-003)."""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestHooksContract(unittest.TestCase):
    def _run_hook(self, event: str, payload: dict, data_dir: Path, platform: str = "antigravity") -> tuple:
        env = {
            "HOME": str(Path.home()),
            "PATH": "/usr/bin:/bin",
            "PLUGIN_ROOT": str(REPO_ROOT),
            "PLUGIN_DATA": str(data_dir),
            "ANVIL_DATA_DIR": str(data_dir),
            "ANVIL_SKIP_LIVE_GH": "1",
        }
        cmd = ["/bin/sh", str(REPO_ROOT / "scripts" / "run-hook.sh"), event]
        if platform != "antigravity":
            cmd.extend(["--platform", platform])
        t0 = time.monotonic()
        proc = subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True, timeout=10, env=env, check=False)
        return proc.returncode, json.loads(proc.stdout), (time.monotonic() - t0) * 1000.0, proc.stderr

    def test_pre_invocation_fast_exit_under_25ms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            times = []
            for _ in range(3):
                code, out, ms, _ = self._run_hook(
                    "pre-invocation",
                    {"conversationId": "c1", "invocationNum": 2, "initialNumSteps": 6, "cwd": str(REPO_ROOT)},
                    Path(td),
                )
                self.assertEqual(code, 0)
                self.assertEqual(out, {})
                times.append(ms)
            self.assertLess(sorted(times)[1], 25.0, f"Median PreInvocation latency too high: {times}")

    def test_post_tool_use_absent_result_resilience_and_doom_loop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dd, art = Path(td) / "data", Path(td) / "art"
            art.mkdir()
            for _ in range(3):
                code, out, _, _ = self._run_hook(
                    "post-tool-use",
                    {"conversationId": "loop-conv", "toolCall": {"id": "t1", "name": "run_command", "args": {"CommandLine": "pytest"}}, "error": "AssertionError: boom"},
                    dd,
                )
                self.assertEqual(code, 0)
                self.assertEqual(out, {})
            code, out, _, _ = self._run_hook(
                "pre-invocation",
                {"conversationId": "loop-conv", "invocationNum": 0, "artifactDirectoryPath": str(art), "cwd": str(REPO_ROOT)},
                dd,
            )
            self.assertEqual(code, 0)
            self.assertIn("DOOM-LOOP BREAKER", out["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_post_tool_use_redacts_secret_when_result_present(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
            code, out, _, _ = self._run_hook(
                "post-tool-use",
                {"conversationId": "sec-conv", "toolCall": {"id": "t2", "name": "run_command", "args": {"CommandLine": "env"}}, "result": f"TOKEN={fake_tok}", "error": ""},
                Path(td),
            )
            self.assertEqual(code, 0)
            self.assertIn("[REDACTED:github_token]", out["overwriteResult"])
            self.assertNotIn(fake_tok, out["overwriteResult"])

    def test_stop_loop_guard_respects_continuation_active(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code, out, _, _ = self._run_hook(
                "stop",
                {"conversationId": "stop-c1", "continuationActive": True, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "cwd": str(REPO_ROOT)},
                Path(td),
            )
            self.assertEqual(code, 0)
            self.assertEqual(out, {})

    def test_claude_and_cursor_native_payload_adapters(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            claude_pl = {"conversationId": "p1", "cwd": str(REPO_ROOT), "toolCall": {"id": "1", "name": "Bash", "args": {"command": "git push --force origin main"}}}
            c_code, c_out, _, _ = self._run_hook("pre-tool-use", claude_pl, Path(td), platform="claude")
            self.assertEqual(c_code, 2)
            self.assertEqual(c_out["hookSpecificOutput"]["permissionDecision"], "deny")

            # Real Cursor beforeShellExecution payload shape (no toolCall wrapper!)
            cursor_pl = {"command": "rm -rf /", "cwd": str(REPO_ROOT)}
            cur_code, cur_out, _, _ = self._run_hook("pre-tool-use", cursor_pl, Path(td), platform="cursor")
            self.assertEqual(cur_code, 0)
            self.assertEqual(cur_out["permission"], "deny")

    def test_pre_invocation_reads_exact_transcript_tokens_and_cache_pct(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dd, art = Path(td) / "data", Path(td) / "art"
            art.mkdir()
            tr = Path(td) / "transcript.jsonl"
            tr.write_text(
                json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "input_tokens": 5000, "cache_read_tokens": 120000}) + "\n",
                encoding="utf-8",
            )
            code, out, _, _ = self._run_hook(
                "pre-invocation",
                {"conversationId": "tok-1", "invocationNum": 0, "transcriptPath": str(tr), "artifactDirectoryPath": str(art), "cwd": str(REPO_ROOT)},
                dd,
            )
            self.assertEqual(code, 0)
            msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("125k tokens", msg)
            self.assertIn("cache 96%", msg)


if __name__ == "__main__":
    unittest.main()
