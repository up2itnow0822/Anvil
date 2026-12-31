"""Zero-mock lifecycle hook protojson contract, minimal-PATH, <25ms latency, Cursor, and doom-loop tests (REQ-003)."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestHooksContract(unittest.TestCase):
    def _hook_env(self, data_dir: Path) -> dict:
        env = {
            "HOME": str(Path.home()),
            "PATH": "/usr/bin:/bin",
            "PLUGIN_ROOT": str(REPO_ROOT),
            "PLUGIN_DATA": str(data_dir),
            "ANVIL_DATA_DIR": str(data_dir),
            "ANVIL_SKIP_LIVE_GH": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if "ANVIL_PYTHON" in os.environ:
            env["ANVIL_PYTHON"] = os.environ["ANVIL_PYTHON"]
        return env

    def _run_hook(self, event: str, payload: dict, data_dir: Path, platform: str = "antigravity") -> tuple:
        cmd = ["/bin/sh", str(REPO_ROOT / "scripts" / "run-hook.sh"), event]
        if platform != "antigravity":
            cmd.extend(["--platform", platform])
        t0 = time.monotonic()
        proc = subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True, timeout=10, env=self._hook_env(data_dir), check=False)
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

    def test_pre_tool_use_blocks_net_new_innerhtml_and_allows_clean_dom(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, data_dir = root / "repo", root / "data"
            repo.mkdir()
            target = repo / "app.js"

            deny_payload = {
                "conversationId": "sec-edit-1",
                "cwd": str(repo),
                "toolCall": {
                    "id": "e1",
                    "name": "write_file",
                    "args": {"Path": str(target), "Content": "node.innerHTML = payload;\n"},
                },
            }
            code, out, _, err = self._run_hook("pre-tool-use", deny_payload, data_dir)
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(out["decision"], "deny")
            self.assertIn("xss-innerhtml", out["reason"])

            allow_payload = {
                "conversationId": "sec-edit-1",
                "cwd": str(repo),
                "toolCall": {
                    "id": "e2",
                    "name": "write_file",
                    "args": {"Path": str(target), "Content": "node.textContent = payload;\n"},
                },
            }
            code, out, _, err = self._run_hook("pre-tool-use", allow_payload, data_dir)
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(out, {"decision": "allow"})

    def test_session_start_delivers_pending_handoffs_once_on_supported_hosts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, data_dir = root / "repo", root / "data"
            repo.mkdir()
            env = self._hook_env(data_dir)
            subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True, timeout=10)
            (repo / ".anvil.json").write_text('{"hostContext": false}', encoding="utf-8")

            claude_payload = {
                "session_id": "fresh-session",
                "transcript_path": str(root / "transcript.jsonl"),
                "cwd": str(repo),
                "hook_event_name": "SessionStart",
                "source": "startup",
            }
            content = "Reviewed a draft. " * 200 + "Resume the local documentation draft."
            context = f"[anvil] Pending context-relay handoff:\n{content}"
            cases = [
                ("claude", claude_payload, {
                    "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context},
                }),
                ("antigravity", {"cwd": str(repo), "conversationId": "fresh-session"}, {
                    "injectSteps": [{"systemMessage": {"systemMessage": context}}],
                }),
            ]
            for platform_name, payload, expected in cases:
                with self.subTest(platform=platform_name):
                    proc = subprocess.run(
                        [str(REPO_ROOT / "bin" / "anvil"), "state", "handoff_save", "--content", content],
                        cwd=repo, env=env, check=True, capture_output=True, text=True, timeout=10,
                    )
                    self.assertTrue(json.loads(proc.stdout)["saved"])

                    code, out, _, err = self._run_hook("session-start", payload, data_dir, platform_name)
                    self.assertEqual((code, out, err), (0, expected, ""))
                    code, out, _, _ = self._run_hook("session-start", payload, data_dir, platform_name)
                    self.assertEqual((code, out), (0, {}))

    def test_unsupported_session_start_leaves_handoff_pending(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, data_dir = root / "repo", root / "data"
            repo.mkdir()
            env = self._hook_env(data_dir)
            subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True, timeout=10)
            subprocess.run(
                [str(REPO_ROOT / "bin" / "anvil"), "state", "handoff_save", "--content", "Keep this handoff pending."],
                cwd=repo, env=env, check=True, capture_output=True, text=True, timeout=10,
            )
            payload = {"cwd": str(repo), "conversation_id": "fresh-session"}
            code, out, _, _ = self._run_hook("session-start", payload, data_dir, platform="cursor")
            self.assertEqual((code, out), (0, {"permission": "allow"}))

            proc = subprocess.run(
                [str(REPO_ROOT / "bin" / "anvil"), "state", "status"],
                cwd=repo, env=env, check=True, capture_output=True, text=True, timeout=10,
            )
            self.assertTrue(json.loads(proc.stdout)["pending_handoff"])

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

    def _notice(self, root: Path, *records: dict) -> str:
        transcript = root / "transcript.jsonl"
        transcript.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        code, out, _, err = self._run_hook(
            "pre-invocation",
            {"conversationId": "usage", "invocationNum": 0, "transcriptPath": str(transcript), "cwd": str(root)},
            root / "data",
        )
        self.assertEqual((code, err), (0, ""))
        return out["injectSteps"][0]["systemMessage"]["systemMessage"] if out else ""

    def test_measured_usage_rearms_alert_after_a_low_sample(self) -> None:
        # REQ-011: the same conversation can cross the handoff threshold twice.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            high = {"input_tokens": 125000}
            self.assertIn("Context alert", self._notice(root, high))
            self.assertEqual(self._notice(root, {"tool_output": "x" * 610000}), "")
            self.assertEqual(self._notice(root, high), "")
            self.assertEqual(self._notice(root, {"input_tokens": 55}), "")
            self.assertIn("Context alert", self._notice(root, high))

    def test_tool_bytes_alone_cannot_supply_a_context_sample(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tool_output = {"tool_output": "x" * 610000}
            self.assertEqual(self._notice(root, {"input_tokens": 5}, tool_output), "")
            self.assertEqual(self._notice(root, {"input_tokens": 125000}, tool_output), "")

    def test_nested_usage_includes_cache_writes_in_total_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            usage = {"input_tokens": 5000, "cache_read_input_tokens": 110000, "cache_creation_input_tokens": 10000}
            msg = self._notice(Path(td), {"type": "assistant", "message": {"usage": usage}})
            self.assertIn("125k tokens, cache 88%", msg)

    def test_null_optional_counts_preserve_proven_context_alerts(self) -> None:
        partial_usage = {"input_tokens": 5000, "cache_read_input_tokens": 120000, "cache_creation_input_tokens": None}
        cases = (
            {"input_tokens": 125000, "cache_read_tokens": None},
            {"usage": {"input_tokens": 125000, "cache_read_input_tokens": None}},
            {"message": {"usage": partial_usage}},
        )
        for record in cases:
            with self.subTest(record=record), tempfile.TemporaryDirectory() as td:
                msg = self._notice(Path(td), record)
                self.assertIn("Context alert (at least 125k tokens)", msg)
                self.assertNotIn("%", msg)

    def test_partial_usage_cannot_lower_or_rearm_a_context_band(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            partial_warn = {"input_tokens": 85000, "cache_read_tokens": None}
            high = {"input_tokens": 125000, "cache_read_tokens": None}
            low = {"input_tokens": 55}
            partial_low = {"input_tokens": 55, "cache_read_tokens": None}
            msg = self._notice(root, partial_warn)
            self.assertIn("Context gauge: at least 85k tokens (warning threshold reached)", msg)
            self.assertEqual(self._notice(root, low, partial_low), "")
            self.assertEqual(self._notice(root, partial_warn), "")
            self.assertIn("Context alert", self._notice(root, high))
            self.assertEqual(self._notice(root, partial_warn), "")
            self.assertEqual(self._notice(root, low, partial_low), "")
            self.assertEqual(self._notice(root, high), "")
            self.assertEqual(self._notice(root, low), "")
            self.assertIn("Context alert", self._notice(root, high))

    def test_invalid_optional_counts_skip_the_sample_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            msg = self._notice(
                Path(td), {"usage": {"input_tokens": 85000}},
                {"input_tokens": 101000, "cache_read_tokens": -1},
                {"input_tokens": True, "cache_read_tokens": 120000},
                {"usage": {"input_tokens": 101000, "cache_creation_input_tokens": False}},
                {"usage": {"input_tokens": 10, "cache_read_input_tokens": "unavailable"}},
                {"usage": {"input_tokens": 101000, "cache_read_input_tokens": None, "cache_creation_input_tokens": -1}},
                {"input_tokens": None, "cache_read_tokens": 125000},
            )
            self.assertIn("85k tokens", msg)
            self.assertNotIn("cache", msg)


if __name__ == "__main__":
    unittest.main()
