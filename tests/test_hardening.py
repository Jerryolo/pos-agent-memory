# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Hardening tests (original 10). Two tests targeted the private engine loader and are replaced
by equivalent checks that no private engine is needed or bundled (see test_no_private_engine_*)."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import test_integrated as fixtures
from test_integrated import EV, ID, NOTE

from pos_agent_memory.memory import Blocked, params_for

SRC = Path(__file__).resolve().parents[1] / "src"


class Hardening(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.Integration()
        self.f.setUp()

    def tearDown(self):
        self.f.tearDown()

    def test_RT01_duplicate_json_rejected(self):
        g = self.f.grant()
        g = '{"limits":{"note":"misleading"},' + g[1:]
        self.assertEqual(self.f.run_action(g)["verdict"], "REJECT")
        self.assertFalse(self.f.files())

    def test_RT02_pending_checkpoint(self):
        self.f.run_action()
        self.f.reopen()
        self.assertEqual(self.f.m.status(ID)["task"]["state"], "PENDING")
        self.assertEqual(self.f.run_action(self.f.grant())["verdict"], "ACT_NOW")

    def test_explicit_plan(self):
        self.f.m.plan(ID, NOTE, EV)
        self.f.reopen()
        self.assertEqual(self.f.m.status(ID)["task"]["checkpoint"], "PLANNED")
        self.assertEqual(self.f.run_action(self.f.grant())["verdict"], "ACT_NOW")

    def test_changed_pending(self):
        self.f.m.plan(ID, NOTE, EV)
        g = self.f.grant(limits=params_for(ID, "new", EV))
        self.assertEqual(self.f.run_action(g, note="new")["verdict"], "REJECT")
        self.assertFalse(self.f.files())

    def test_invalid_json(self):
        self.assertEqual(self.f.run_action("{")["verdict"], "REJECT")
        self.assertFalse(self.f.files())

    def test_partial_witness_commit(self):
        from pos_agent_memory.memory import replace_file

        def fail_after(path, data):
            replace_file(path, data)
            raise OSError("simulated interruption after witness update")

        with patch("pos_agent_memory.memory.replace_file", side_effect=fail_after):
            with self.assertRaises(OSError):
                self.f.run_action(self.f.grant())
        self.assertFalse(self.f.files())
        self.assertRaises(Blocked, fixtures.open_worker, self.f.args())

    def test_no_private_engine_needed(self):
        # Replaces original test_no_core_fallback: the package must import and run without any
        # external engine path or private package.
        env = dict(os.environ)
        env.pop("HGI_POS_PATH", None)
        env["PYTHONPATH"] = str(SRC)
        code = "import sys, pos_agent_memory; assert 'pos' not in sys.modules, 'private engine imported'; print('ok')"
        p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("ok", p.stdout)

    def test_no_private_engine_bundled(self):
        # Replaces original test_source_pin_mismatch: no engine module may ship in the package.
        pkg = SRC / "pos_agent_memory"
        self.assertFalse((pkg / "pos").exists())
        self.assertFalse((SRC / "pos").exists())
        for f in pkg.rglob("*.py"):
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("import pos\n", text, f.name)
            self.assertNotIn("from pos ", text, f.name)
            self.assertNotIn("from pos.", text, f.name)
            self.assertNotIn("bootstrap", text, f.name)

    def test_non_nfc_rejected_by_reference_gate(self):
        with self.assertRaises(ValueError):
            self.f.grant(limits=params_for(ID, "cafe\u0301", EV))
        self.assertFalse(self.f.files())

    def test_witness_write_failure(self):
        with patch("pos_agent_memory.memory.replace_file", side_effect=OSError("synthetic disk failure")):
            with self.assertRaises(OSError):
                self.f.run_action(self.f.grant())
        self.assertFalse(self.f.files())
        self.f.reopen()
        self.assertIsNone(self.f.m.status(ID)["task"])


if __name__ == "__main__":
    unittest.main()
