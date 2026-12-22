"""REQ-018: concurrent first-use initialization preserves all state."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path

from server.state_setup import initialize_state

ROOT = Path(__file__).resolve().parents[1]
WORKER = r'''
import sys, time
from pathlib import Path
from server.state_db import StateDB
root, number = Path(sys.argv[1]), sys.argv[2]
(root / ("ready-" + number)).touch()
while not (root / "go").exists():
    time.sleep(0.002)
db = StateDB(root / "data")
db.record_receipt(root, "custom", "pass", number, {"worker": number}, head_sha="test")
db.save_handoff(root, number, number)
'''


class StateStartupTests(unittest.TestCase):
    def run_workers(self, root: Path, count: int = 16) -> None:
        workers = [subprocess.Popen([sys.executable, "-c", WORKER, str(root), str(i)],
                                    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                   for i in range(count)]
        try:
            deadline = time.monotonic() + 20
            while len(list(root.glob("ready-*"))) != count:
                if time.monotonic() > deadline or any(p.poll() is not None for p in workers):
                    self.fail("workers did not reach startup barrier")
                time.sleep(0.01)
            (root / "go").touch()
            results = [p.communicate(timeout=20) for p in workers]
            failures = [(p.returncode, err.decode()) for p, (_, err) in zip(workers, results) if p.returncode]
            self.assertEqual(failures, [])
        finally:
            for p in workers:
                if p.poll() is None:
                    p.kill()
                p.communicate()

    def assert_rows(self, root: Path, expected: int) -> None:
        with closing(sqlite3.connect(str(root / "data" / "state.sqlite"))) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            for table, field in (("receipts", "summary"), ("handoffs", "conversation_id")):
                rows = conn.execute("SELECT " + field + " FROM " + table).fetchall()
                self.assertEqual(len(rows), expected)
                self.assertEqual({row[0] for row in rows}, {str(i) for i in range(expected)})

    def test_cold_and_hot_concurrent_processes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.run_workers(root)
            self.assert_rows(root, 16)
            for path in root.glob("ready-*"):
                path.unlink()
            (root / "go").unlink()
            self.run_workers(root)
            with closing(sqlite3.connect(str(root / "data" / "state.sqlite"))) as conn:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                for table, field in (("receipts", "summary"), ("handoffs", "conversation_id")):
                    rows = conn.execute("SELECT " + field + ", count(*) FROM " + table + " GROUP BY " + field).fetchall()
                    self.assertEqual(dict(rows), {str(i): 2 for i in range(16)})

    def test_initialization_succeeds_after_real_lock_releases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with closing(sqlite3.connect(str(root / "state.sqlite"))) as conn:
                conn.execute("CREATE TABLE held (x)")
                conn.execute("BEGIN")
                conn.execute("SELECT * FROM held").fetchall()
                worker = subprocess.Popen(
                    [sys.executable, "-c", "from pathlib import Path; from server.state_db import StateDB; StateDB(Path(__import__('sys').argv[1]))", str(root)],
                    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                try:
                    time.sleep(0.4)
                    self.assertIsNone(worker.poll(), "startup did not wait for the lock")
                    conn.rollback()
                    _, stderr = worker.communicate(timeout=7)
                    self.assertEqual(worker.returncode, 0, stderr.decode())
                finally:
                    if worker.poll() is None:
                        worker.kill()
                    worker.communicate()
            with closing(sqlite3.connect(str(root / "state.sqlite"))) as conn:
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_wal_schema_waits_for_writer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with closing(sqlite3.connect(str(root / "state.sqlite"))) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("CREATE TABLE held (x)")
                worker = subprocess.Popen(
                    [sys.executable, "-c", "from pathlib import Path; from server.state_db import StateDB; StateDB(Path(__import__('sys').argv[1]))", str(root)],
                    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                try:
                    time.sleep(3.7)
                    self.assertIsNone(worker.poll(), "schema setup stopped waiting too soon")
                    conn.commit()
                    _, stderr = worker.communicate(timeout=4)
                    self.assertEqual(worker.returncode, 0, stderr.decode())
                finally:
                    if worker.poll() is None:
                        worker.kill()
                    worker.communicate()
            with closing(sqlite3.connect(str(root / "state.sqlite"))) as conn:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertIsNotNone(conn.execute("SELECT name FROM sqlite_master WHERE name='receipts'").fetchone())

    def test_schema_statements_share_one_lock_budget(self) -> None:
        # Each new table meets a different short writer. If SQLite waits
        # per statement, all of them can succeed long after the deadline.
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "state.sqlite"
            with closing(sqlite3.connect(db)) as conn, closing(
                sqlite3.connect(db, check_same_thread=False)
            ) as writer:
                conn.execute("PRAGMA journal_mode=WAL")
                statements = [f"CREATE TABLE IF NOT EXISTS part_{i} (x);" for i in range(20)]
                seen = set()
                releases = []

                def hold_first_attempt(sql: str) -> None:
                    if sql in statements and sql not in seen:
                        writer.execute("BEGIN IMMEDIATE")
                        seen.add(sql)
                        release = threading.Timer(0.04, writer.rollback)
                        releases.append(release)
                        release.start()

                conn.set_trace_callback(hold_first_attempt)
                try:
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        initialize_state(conn, "".join(statements), time.monotonic() + 0.5)
                finally:
                    conn.set_trace_callback(None)
                    for release in releases:
                        release.join()
                self.assertGreaterEqual(len(seen), 2)
                self.assertLess(len(seen), len(statements))
                initialize_state(conn, "".join(statements), time.monotonic() + 2)
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                self.assertEqual(len(tables), len(statements))

    def test_persistent_lock_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            with closing(sqlite3.connect(str(root / "data" / "state.sqlite"))) as conn:
                conn.execute("CREATE TABLE held (x)")
                conn.execute("BEGIN EXCLUSIVE")
                start = time.monotonic()
                result = subprocess.run(
                    [sys.executable, "-m", "server.cli", "--data-dir", str(root / "data"), "state", "status"],
                    cwd=ROOT, capture_output=True, timeout=9,
                )
                self.assertEqual(result.returncode, 1)
                self.assertNotIn(b"Traceback", result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "error")
                self.assertIn("locked", json.loads(result.stdout)["error"])
                self.assertGreater(time.monotonic() - start, 4)
                self.assertLess(time.monotonic() - start, 8)

    def test_invalid_database_error_is_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "state.sqlite").write_bytes(b"not a sqlite database")
            start = time.monotonic()
            result = subprocess.run([sys.executable, "-c", "from pathlib import Path; from server.state_db import StateDB; StateDB(Path(__import__('sys').argv[1]))", str(root)], cwd=str(ROOT), capture_output=True, timeout=3)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"not a database", result.stderr)
            self.assertLess(time.monotonic() - start, 2)


if __name__ == "__main__":
    unittest.main()
