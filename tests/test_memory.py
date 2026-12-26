# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Legacy memory core (original v0.1 tests, 21)."""

import concurrent.futures
import contextlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pos_agent_memory.errors import Blocked
from pos_agent_memory.legacy import LegacyMemory as Memory

WORKER = Path(__file__).with_name("legacy_worker.py")


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "state.db"
        self.effects = Path(self.tmp.name) / "effects.txt"
        self.m = Memory.initialize(self.db)
        self.addCleanup(self.m.close)
        self.m.plan("a", {"x": 1}, "step-1")

    def claim(self):
        return self.m.claim("a", approved=True)

    def worker(self, mode):
        return subprocess.run(
            [sys.executable, str(WORKER), str(self.db), str(self.effects), "a", mode], capture_output=True, text=True
        )

    def test_missing_db_no_create(self):
        p = self.db.with_name("missing.db")
        with self.assertRaises(Blocked):
            Memory(p)
        self.assertFalse(p.exists())

    def test_no_overwrite(self):
        with self.assertRaises(FileExistsError):
            Memory.initialize(self.db)

    def test_no_approval(self):
        self.assertEqual(self.m.claim("a")["verdict"], "REJECT")
        self.assertEqual(self.m.status("a")["state"], "PENDING")

    def test_truthy_not_approval(self):
        self.assertEqual(self.m.claim("a", approved=1)["verdict"], "REJECT")

    def test_replan_same(self):
        self.assertEqual(self.m.plan("a", {"x": 1}, "changed")["checkpoint"], "step-1")

    def test_changed_payload(self):
        with self.assertRaises(Blocked):
            self.m.plan("a", {"x": 2}, "step-1")

    def test_unknown(self):
        with self.assertRaises(Blocked):
            self.m.claim("missing", approved=True)

    def test_claim_once(self):
        self.assertEqual(self.claim()["verdict"], "ACT_NOW")
        self.assertEqual(self.claim()["verdict"], "WAIT")

    def test_bad_token(self):
        self.claim()
        with self.assertRaises(Blocked):
            self.m.complete("a", "bad", {}, "done")
        self.assertEqual(self.m.status("a")["state"], "IN_FLIGHT")

    def test_complete_replay(self):
        t = self.claim()["token"]
        self.m.complete("a", t, {"ok": True}, "done")
        with self.assertRaises(Blocked):
            self.m.complete("a", t, {}, "done")

    def test_restart_done(self):
        t = self.claim()["token"]
        self.m.complete("a", t, 123, "step-2")
        with contextlib.closing(Memory(self.db)) as m:
            self.assertEqual(m.status("a")["checkpoint"], "step-2")
            self.assertEqual(m.status("a")["result"], 123)
            self.assertEqual(m.claim("a", approved=True)["verdict"], "SILENCE")

    def test_crash_after_effect(self):
        self.assertEqual(self.worker("after").returncode, 71)
        p = self.worker("none")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)["verdict"], "WAIT")
        self.assertEqual(self.effects.read_text(), "a\n")

    def test_crash_before_effect(self):
        self.assertEqual(self.worker("before").returncode, 70)
        self.assertEqual(json.loads(self.worker("none").stdout)["verdict"], "WAIT")
        self.assertFalse(self.effects.exists())

    def test_normal_subprocess_replay(self):
        self.assertEqual(self.worker("none").returncode, 0)
        self.assertEqual(json.loads(self.worker("none").stdout)["verdict"], "SILENCE")
        self.assertEqual(self.effects.read_text(), "a\n")

    def test_concurrent_claim(self):
        def go(_):
            with contextlib.closing(Memory(self.db)) as m:
                return m.claim("a", approved=True)["verdict"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            v = list(pool.map(go, range(16)))
        self.assertEqual(v.count("ACT_NOW"), 1)
        self.assertEqual(v.count("WAIT"), 15)

    def test_concurrent_process_effect(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            runs = list(pool.map(lambda _: self.worker("none"), range(6)))
        self.assertTrue(all(p.returncode == 0 for p in runs), [p.stderr for p in runs])
        self.assertEqual(self.effects.read_text(), "a\n")
        self.assertEqual(self.m.status("a")["state"], "DONE")
        self.assertEqual(self.m.verify()["events"], 3)

    def test_state_tamper(self):
        with contextlib.closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE tasks SET snapshot=?", ("{}",))
        with self.assertRaises(Blocked):
            self.claim()

    def test_chain_tamper(self):
        with contextlib.closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE events SET hash=?", ("f" * 64,))
        with self.assertRaises(Blocked):
            self.claim()

    def test_deleted_event(self):
        self.claim()
        with contextlib.closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM events WHERE seq=2")
        with self.assertRaises(Blocked):
            self.m.verify()

    def test_nan_reject(self):
        with self.assertRaises(ValueError):
            self.m.plan("b", {"x": float("nan")}, "start")

    def test_distinct_id_is_distinct(self):
        self.claim()
        self.m.plan("b", {"x": 1}, "start")
        self.assertEqual(self.m.claim("b", approved=True)["verdict"], "ACT_NOW")


if __name__ == "__main__":
    unittest.main(verbosity=2)
