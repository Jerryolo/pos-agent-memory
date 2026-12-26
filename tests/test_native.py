# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Agent-native facade tests (original 41 = 15 strict + 15 memo inherited + 11 facade/memo)."""

import contextlib
import hashlib
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_anchor as base

from pos_agent_memory.memory import NativeMemory
from pos_agent_memory.native import dispatch


class NativeStrict(base.AnchorTests):
    def open(self, client=None):
        return NativeMemory(*self.args, client or self.client)


class NativeMemo(base.AnchorTests):
    def open(self, client=None):
        return NativeMemory(*self.args, client or self.client, memo=True)

    def test_native_pending_and_unknown(self):
        with contextlib.closing(self.open()) as m:
            self.assertEqual(m.status(self.ident)["state"], "UNKNOWN")
            m.plan(self.ident, self.note, self.ev)
            r = m.status(self.ident)
            self.assertEqual(
                (r["state"], r["next_action"], r["pos_verdict"], r["authorises_execution"]),
                ("PENDING", "AWAIT_OPERATOR_GRANT", None, False),
            )
        with contextlib.closing(self.open()) as m:
            self.assertEqual(m.status(self.ident)["state"], "PENDING")

    def test_native_json_and_replay(self):
        with contextlib.closing(self.open()) as m:

            def call(q):
                return json.loads(dispatch(m, json.dumps(q)))

            q = {"op": "plan", "id": self.ident, "note": self.note, "evidence": self.ev}
            self.assertEqual(call(q)["state"], "PENDING")
            q.update(op="execute", received_at=self.t.isoformat())
            self.assertEqual(call(q)["pos_verdict"], "REJECT")
            q["grant"] = self.grant()
            self.assertEqual(call(q)["pos_verdict"], "ACT_NOW")
            replay = call(q)
            self.assertEqual(replay["execution_verdict"], "SILENCE")
            self.assertIsNone(replay["pos_verdict"])
            r = call({"op": "status", "id": self.ident})
            self.assertEqual(r["next_action"], "RETURN_STORED_RESULT")
            self.assertFalse(r["authorises_execution"])
        self.assertEqual(len(self.effects()), 1)

    def test_native_strict_json(self):
        with contextlib.closing(self.open()) as m:
            for raw in (
                '{"op":"status","op":"execute"}',
                "[]",
                '{"op":"reset"}',
                '{"op":"search","limit":true}',
                '{"op":"search","limit":NaN}',
                '{"op":"status","id":"operation-022","grant":true}',
            ):
                self.assertFalse(json.loads(dispatch(m, raw))["ok"])
            self.assertFalse(self.effects())

    def test_native_search(self):
        with contextlib.closing(self.open()) as m:
            for n in range(3):
                m.plan("operation-10" + str(n), self.note, self.ev)
            p = m.search("operation-", 2)
            self.assertEqual(len(p["items"]), 2)
            q = m.search("operation-", 2, p["next_cursor"])
            self.assertEqual(len(q["items"]), 1)
            self.assertIsNone(q["next_cursor"])
            self.assertEqual(p["revision"], q["revision"])
            self.assertFalse(p["authorises_execution"])

    def test_native_read_only_reconciliation(self):
        with contextlib.closing(self.open()) as m:
            self.execute(m, self.grant())
            head = self.client.read()
            r = m.inspect(self.ident)
            self.assertEqual(r["observation"], "MATCH")
            self.assertFalse(r["automatic_recovery"])
            self.assertEqual(head, self.client.read())
            self.effects()[0].write_text("different synthetic content")
            r = m.inspect(self.ident)
            self.assertEqual(r["observation"], "MISMATCH")
            self.assertEqual(r["next_action"], "MANUAL_REVIEW")
            self.assertEqual(head, self.client.read())

    def test_native_unavailable_api(self):
        with contextlib.closing(self.open()) as m:
            self.stop()
            r = json.loads(dispatch(m, json.dumps({"op": "status", "id": self.ident})))
            self.assertEqual(r["state"], "BLOCKED")
            self.assertFalse(r["authorises_execution"])

    def test_memo_scope_and_fresh_ledger(self):
        with contextlib.closing(self.open()) as m:
            with m.tx() as s:
                a = m.ledger(s)
                b = m.ledger(s)
                self.assertIsNot(a, b)
                self.assertIsNot(a.records, b.records)
                a.records.clear()
                self.assertTrue(b.records)
                self.assertGreater(m.memo_hits, 0)
            self.assertIsNone(m._verified)
            before = m.full_checks
            with m.tx():
                pass
            self.assertGreater(m.full_checks, before)

    def test_memo_distinct_snapshot_verified(self):
        with contextlib.closing(self.open()) as m:
            with m.tx() as s:
                before = m.full_checks
                m.ledger(s)
                m.ledger(dict(s, revision=s["revision"] + 1))
                self.assertEqual(m.full_checks, before + 1)
            self.assertIsNone(m._verified)

    def test_memo_registry_metadata_checked(self):
        with contextlib.closing(self.open()) as m:
            with m.tx() as s:
                before = m.full_checks
                entry = self.reg.entries[self.owner.key_id]
                self.reg.entries[self.owner.key_id] = replace(entry, note="Synthetic metadata update")
                try:
                    m.ledger(s)
                    self.assertEqual(m.full_checks, before + 1)
                finally:
                    self.reg.entries[self.owner.key_id] = entry

    def test_native_inflight_never_retries(self):
        with contextlib.closing(self.open()) as m:
            path = self.args[2] / (hashlib.sha256(self.ident.encode()).hexdigest() + ".txt")
            path.write_text("Synthetic existing effect")
            r = self.execute(m, self.grant())
            self.assertEqual(r["verdict"], "WAIT")
            head = self.client.read()
            self.assertEqual(m.status(self.ident)["next_action"], "MANUAL_RECONCILIATION")
            self.assertEqual(m.inspect(self.ident)["next_action"], "MANUAL_RECONCILIATION")
            self.assertEqual(self.execute(m, self.grant())["verdict"], "WAIT")
            self.assertEqual(head, self.client.read())
            self.assertEqual(path.read_text(), "Synthetic existing effect")

    def test_memo_witness_still_checked(self):
        with contextlib.closing(self.open()) as m:
            with patch.object(self.client, "read", wraps=self.client.read) as rd:
                m.status(self.ident)
                m.status(self.ident)
                self.assertEqual(rd.call_count, 2)


if __name__ == "__main__":
    unittest.main()
