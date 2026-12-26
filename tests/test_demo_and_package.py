# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""New in 0.3.0: demo story, Result SHA meaning, adapter mapping, package metadata."""

import hashlib
import unittest

import pos_agent_memory
from pos_agent_memory.adapters import decision_from_verdict
from pos_agent_memory.demo import NOTE, run_demo
from pos_agent_memory.gate import Gate, ReferenceGate, Verdict


class DemoAndPackage(unittest.TestCase):
    def test_demo_story(self):
        lines = []
        s = run_demo(out=lines.append)
        self.assertEqual(s["plan"], ("PENDING", "AWAIT_OPERATOR_GRANT"))
        self.assertEqual(s["no_grant"], "REJECT")
        self.assertEqual(s["granted"], "ACT_NOW")
        self.assertEqual(s["restart"], "DONE")
        self.assertEqual(s["replay"], "SILENCE")
        self.assertEqual(s["inspect"], "MATCH")
        self.assertEqual(s["rollback"], "BLOCKED")
        self.assertEqual(s["effects"], 1)

    def test_result_sha_is_note_hash(self):
        s = run_demo(out=lambda _: None)
        self.assertEqual(s["result"], hashlib.sha256(NOTE.encode()).hexdigest())
        self.assertEqual(s["result"], "24ef42ff8d0fc2fea9e3119a021fcc5f17e8aebb220769764e0677f9da2cb945")

    def test_reference_gate_satisfies_protocol(self):
        for name in ("policy_hash", "evaluate", "still_valid", "append_decision", "verify_journal", "initial_journal"):
            self.assertTrue(callable(getattr(ReferenceGate, name)), name)
        self.assertTrue(hasattr(Gate, "evaluate"))

    def test_adapter_unknown_verdict_fails_closed(self):
        self.assertEqual(decision_from_verdict("MAYBE").verdict, Verdict.REJECT)
        self.assertEqual(decision_from_verdict("ACT_NOW").verdict, Verdict.ACT_NOW)
        self.assertEqual(decision_from_verdict("SILENCE").verdict, Verdict.SILENCE)

    def test_version(self):
        self.assertEqual(pos_agent_memory.__version__, "0.3.3")


if __name__ == "__main__":
    unittest.main()
