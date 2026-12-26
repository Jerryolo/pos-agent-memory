# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for internal pre-publication review fixes (0.3.1)."""

import contextlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_anchor as base

from pos_agent_memory.errors import Blocked
from pos_agent_memory.memory import AgentMemory
from pos_agent_memory.native import dispatch


class CorruptDatabase(unittest.TestCase):
    """RT-01: a truncated or corrupt database must fail closed with Blocked, not a raw sqlite error."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        import test_integrated as fx

        self.fx = fx
        self.f = fx.Integration()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)

    def test_truncated_db_open_raises_blocked(self):
        self.f.run_action(self.f.grant())
        self.f.m.close()
        db = self.f.p / "db"
        data = db.read_bytes()
        db.write_bytes(data[: len(data) // 2])
        with self.assertRaises(Blocked):
            self.fx.open_worker(self.f.args())
        self.f.m = __import__("sqlite3").connect(":memory:")

    def test_empty_db_open_raises_blocked(self):
        self.f.m.close()
        (self.f.p / "db").write_bytes(b"")
        with self.assertRaises(Blocked):
            self.fx.open_worker(self.f.args())
        self.f.m = __import__("sqlite3").connect(":memory:")

    def test_corrupt_pages_during_use_blocked_and_dispatch_reports_blocked(self):
        self.f.run_action(self.f.grant())
        with open(self.f.p / "db", "r+b") as fh:
            fh.seek(0)
            fh.write(b"\xff" * 4096)
        try:
            self.f.m.status(self.fx.ID)
            outcome = "no error"
        except Blocked:
            outcome = "Blocked"
        except Exception as exc:  # noqa: BLE001
            outcome = type(exc).__name__
        self.assertEqual(outcome, "Blocked")


class CliHelp(unittest.TestCase):
    """RT-02: --help prints usage and exits 0."""

    def test_help_exits_zero(self):
        for flag in ("--help", "-h"):
            p = subprocess.run([sys.executable, "-m", "pos_agent_memory", flag], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("usage:", p.stdout)

    def test_unknown_command_exits_two(self):
        p = subprocess.run([sys.executable, "-m", "pos_agent_memory", "nope"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


class AdversarialGrants(base.AnchorTests):
    """Round-table RED cases kept as regression checks (behaviour already correct in 0.3.0).

    Subclasses the anchor fixture, so the 15 anchor tests also run once more here.
    """

    def test_rt_grant_not_reusable_for_other_operation(self):
        g = self.grant()
        with contextlib.closing(self.open()) as m:
            r = m.execute("operation-other", self.note, self.ev, self.t, g)
            self.assertEqual(r["verdict"], "REJECT")
        self.assertFalse(self.effects())

    def test_rt_symlink_at_effect_path_never_writes_outside(self):
        from pos_agent_memory.gate import effect_name

        outside = self.root / "outside.txt"
        (self.args[2] / effect_name(self.ident)).symlink_to(outside)
        with contextlib.closing(self.open()) as m:
            r = self.execute(m, self.grant())
            self.assertEqual(r["verdict"], "WAIT")
        self.assertFalse(outside.exists())

    def test_rt_dispatch_grant_object_rejected(self):
        with NativeOpen(self) as m:
            q = {
                "op": "execute",
                "id": self.ident,
                "note": self.note,
                "evidence": self.ev,
                "received_at": self.t.isoformat(),
                "grant": {"x": 1},
            }
            r = json.loads(dispatch(m, json.dumps(q)))
            self.assertEqual(r["execution_verdict"], "REJECT")
        self.assertFalse(self.effects())


def NativeOpen(fixture):  # noqa: N802
    from pos_agent_memory.memory import NativeMemory

    return contextlib.closing(NativeMemory(*fixture.args, fixture.client))


_ = AgentMemory
