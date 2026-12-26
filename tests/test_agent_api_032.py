# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for 0.3.2: fixes from the agent-use test (open errors, reasons, execute state)."""

import contextlib
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_anchor as base

from pos_agent_memory import host
from pos_agent_memory.memory import NativeMemory
from pos_agent_memory.native import dispatch

ROOT = Path(__file__).resolve().parents[1]
BLOCKED_KEYS = {"api", "ok", "state", "next_action", "authorises_execution", "error", "reason"}
NOTE = "Synthetic note 032"
EV = "Owner approved exact synthetic note"
IDENT = "op-032-0001"


class Deployment:
    """A fresh CLI deployment with its witness, in a temporary directory."""

    def __init__(self, chain="t032-chain"):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "deploy"
        host.init_deployment(self.root, chain)
        self.proc = None
        self.start()

    def start(self):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "pos_agent_memory", "serve-witness", str(self.root)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.proc.stdout.readline()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.communicate(timeout=10)

    def cli(self, raw, *args):
        return subprocess.run(
            [sys.executable, "-m", "pos_agent_memory", "call", str(self.root), *args],
            input=raw,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def call(self, q):
        return json.loads(host.call(self.root, q if isinstance(q, str) else json.dumps(q)))

    def grant(self, ident, note, ev, gid="g-1"):
        return host.issue_operator_grant(self.root, grant_id=gid, ident=ident, note=note, evidence=ev)

    def effects(self):
        return sorted((self.root / "agent" / "effects").iterdir())

    def close(self):
        self.stop()
        self.tmp.cleanup()


class OpenErrorsAreJson(unittest.TestCase):
    def setUp(self):
        self.d = Deployment()
        self.addCleanup(self.d.close)
        self.d.call({"op": "plan", "id": IDENT, "note": NOTE, "evidence": EV})

    def assertBlocked(self, p, reason=None):
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr, "")
        self.assertNotIn("Traceback", p.stdout)
        r = json.loads(p.stdout)
        self.assertEqual(set(r), BLOCKED_KEYS)
        self.assertEqual((r["ok"], r["state"], r["next_action"]), (False, "BLOCKED", "MANUAL_REVIEW"))
        self.assertFalse(r["authorises_execution"])
        self.assertRegex(r["reason"], r"^[A-Z_]+$")
        if reason:
            self.assertEqual(r["reason"], reason)
        return r

    def status(self):
        return self.d.cli(json.dumps({"op": "status", "id": IDENT}))

    def test_corrupt_database_fresh_process(self):
        db = self.d.root / "agent" / "memory.sqlite3"
        data = bytearray(db.read_bytes())
        data[100:120] = b"x" * 20
        db.write_bytes(bytes(data))
        self.assertBlocked(self.status(), "DATABASE_CORRUPT")

    def test_truncated_and_empty_database_fresh_process(self):
        db = self.d.root / "agent" / "memory.sqlite3"
        original = db.read_bytes()
        db.write_bytes(original[:512])
        self.assertBlocked(self.status(), "DATABASE_CORRUPT")
        db.write_bytes(b"")
        self.assertIn(self.assertBlocked(self.status())["reason"], ("DATABASE_CORRUPT", "DATABASE_ERROR"))

    def test_witness_down_fresh_process(self):
        self.d.stop()
        self.assertBlocked(self.status(), "EXTERNAL_WITNESS_UNAVAILABLE")
        p = self.d.cli(json.dumps({"op": "execute", "id": IDENT, "note": NOTE, "evidence": EV,
                                   "received_at": "2026-12-26T13:00:00+00:00"}))
        self.assertBlocked(p, "EXTERNAL_WITNESS_UNAVAILABLE")
        self.assertFalse(self.d.effects())

    def test_edited_state_fresh_process(self):
        db = self.d.root / "agent" / "memory.sqlite3"
        with contextlib.closing(sqlite3.connect(db)) as c:
            body, sig = c.execute("SELECT body,sig FROM state WHERE id=1").fetchone()
            c.execute("UPDATE state SET body=? WHERE id=1", (body.replace(NOTE, "Synthetic note 033"),))
            c.commit()
        self.assertBlocked(self.status(), "STATE_SIGNATURE_INVALID")

    def test_database_rollback_fresh_process(self):
        db = self.d.root / "agent" / "memory.sqlite3"
        old = db.read_bytes()
        g, issued = self.d.grant(IDENT, NOTE, EV)
        r = self.d.call({"op": "execute", "id": IDENT, "note": NOTE, "evidence": EV, "received_at": issued, "grant": g})
        self.assertEqual(r["execution_verdict"], "ACT_NOW")
        db.write_bytes(old)
        self.assertBlocked(self.status(), "LOCAL_WITNESS_MISMATCH")
        self.assertEqual(len(self.d.effects()), 1)

    def test_missing_files_and_config(self):
        (self.d.root / "agent" / "witness.head").unlink()
        self.assertBlocked(self.status(), "DEPLOYMENT_MISSING")
        (self.d.root / "deployment.json").write_text("{bad", encoding="utf-8")
        self.assertBlocked(self.status(), "DEPLOYMENT_CONFIG_INVALID")
        (self.d.root / "deployment.json").unlink()
        self.assertBlocked(self.status(), "DEPLOYMENT_CONFIG_MISSING")

    def test_open_native_returns_memory_or_json(self):
        m = host.open_native(self.d.root)
        self.assertIsInstance(m, NativeMemory)
        m.close()
        self.d.stop()
        r = host.open_native(self.d.root)
        self.assertIsInstance(r, str)
        self.assertEqual(json.loads(r)["reason"], "EXTERNAL_WITNESS_UNAVAILABLE")

    def test_blocked_reason_leaks_no_path_or_key(self):
        self.d.stop()
        out = self.status().stdout
        key = (self.d.root / "host_keys" / "state.key").read_bytes().hex()
        for secret in (str(self.d.root), self.d.root.name, "memory.sqlite3", "host_keys", key):
            self.assertNotIn(secret, out)
        self.assertNotRegex(out, r"[0-9a-f]{32}")

    def test_unreadable_request_file(self):
        p = self.d.cli("", str(self.d.root / "no-such-request.json"))
        self.assertEqual(p.returncode, 0)
        r = json.loads(p.stdout)
        self.assertEqual((r["state"], r["reason"]), ("INVALID_REQUEST", "REQUEST_UNREADABLE"))
        self.assertNotIn(str(self.d.root), p.stdout)


class ReasonsAndExecuteState(base.AnchorTests):
    def call(self, m, q):
        return json.loads(dispatch(m, q if isinstance(q, str) else json.dumps(q)))

    def open_native(self):
        return contextlib.closing(NativeMemory(*self.args, self.client))

    def test_invalid_request_reasons(self):
        cases = {
            "not json": "INVALID_JSON",
            "[]": "NOT_AN_OBJECT",
            '{"op":"status","op":"execute"}': "DUPLICATE_KEY_OR_NONFINITE",
            '{"op":"search","limit":NaN}': "DUPLICATE_KEY_OR_NONFINITE",
            '{"op":"reset","id":"operation-022"}': "UNKNOWN_OPERATION",
            '{"op":"status","id":"operation-022","grant":true}': "UNKNOWN_FIELD",
            '{"op":"status"}': "MISSING_FIELD",
            '{"op":"status","id":"abc"}': "INVALID_OPERATION_ID",
            '{"op":"status","id":"../etc/passwd"}': "INVALID_OPERATION_ID",
            '{"op":"execute","id":"operation-022","note":"n","evidence":"e"}': "MISSING_FIELD",
            '{"op":"execute","id":"operation-022","note":"n","evidence":"e","received_at":"yesterday"}':
                "INVALID_RECEIVED_AT",
            '{"op":"execute","id":"operation-022","note":"n","evidence":"e","received_at":5}': "INVALID_RECEIVED_AT",
            '{"op":"execute","id":"operation-022","note":"n","evidence":"e","received_at":"2026-12-26T13:00:00"}':
                "TIMEZONE_REQUIRED",
            '{"op":"search","limit":true}': "INVALID_FIELD_VALUE",
            "x" * 50001: "INVALID_REQUEST_SIZE",
        }
        with self.open_native() as m:
            for raw, reason in cases.items():
                r = self.call(m, raw)
                self.assertEqual((r["ok"], r["state"], r["reason"]), (False, "INVALID_REQUEST", reason), raw[:60])
                self.assertEqual(r["next_action"], "FIX_REQUEST")
                self.assertFalse(r["authorises_execution"])
        self.assertFalse(self.effects())

    def test_blocked_reasons_when_open(self):
        with self.open_native() as m:
            m.plan(self.ident, self.note, self.ev)
            r = self.call(m, {"op": "plan", "id": self.ident, "note": "other synthetic note", "evidence": self.ev})
            self.assertEqual(
                (r["state"], r["reason"], r["error"]), ("BLOCKED", "SAME_ID_DIFFERENT_PARAMETERS", "Blocked")
            )
            r = self.call(m, {"op": "plan", "id": self.ident, "note": "", "evidence": self.ev})
            self.assertEqual((r["state"], r["reason"]), ("BLOCKED", "INVALID_NOTE_OR_EVIDENCE"))
            self.stop()
            r = self.call(m, {"op": "status", "id": self.ident})
            self.assertEqual((r["state"], r["reason"]), ("BLOCKED", "EXTERNAL_WITNESS_UNAVAILABLE"))

    def test_execute_responses_carry_state_and_next_action(self):
        q = {"op": "execute", "id": self.ident, "note": self.note, "evidence": self.ev,
             "received_at": self.t.isoformat()}
        with self.open_native() as m:
            r = self.call(m, q)
            self.assertEqual((r["execution_verdict"], r["state"], r["next_action"]),
                             ("REJECT", "PENDING", "AWAIT_OPERATOR_GRANT"))
            self.call(m, {"op": "plan", "id": self.ident, "note": self.note, "evidence": self.ev})
            q["grant"] = self.grant()
            r = self.call(m, q)
            self.assertEqual((r["execution_verdict"], r["state"], r["next_action"]),
                             ("ACT_NOW", "DONE", "RETURN_STORED_RESULT"))
            r = self.call(m, q)
            self.assertEqual((r["execution_verdict"], r["state"], r["next_action"]),
                             ("SILENCE", "DONE", "RETURN_STORED_RESULT"))
            r = self.call(m, dict(q, note="different synthetic note"))
            self.assertEqual((r["execution_verdict"], r["state"], r["next_action"]),
                             ("REJECT", "DONE", "RETURN_STORED_RESULT"))
            self.assertFalse(r["authorises_execution"])
        self.assertEqual(len(self.effects()), 1)

    def test_execute_inflight_state(self):
        path = self.args[2] / (hashlib.sha256(self.ident.encode()).hexdigest() + ".txt")
        path.write_text("Synthetic existing effect")
        with self.open_native() as m:
            self.call(m, {"op": "plan", "id": self.ident, "note": self.note, "evidence": self.ev})
            q = {"op": "execute", "id": self.ident, "note": self.note, "evidence": self.ev,
                 "received_at": self.t.isoformat(), "grant": self.grant()}
            for _ in range(2):
                r = self.call(m, q)
                self.assertEqual((r["execution_verdict"], r["state"], r["next_action"]),
                                 ("WAIT", "IN_FLIGHT", "MANUAL_RECONCILIATION"))
            s = self.call(m, {"op": "status", "id": self.ident})
            i = self.call(m, {"op": "inspect", "id": self.ident})
            self.assertEqual(s["next_action"], i["next_action"])
            self.assertEqual(s["next_action"], "MANUAL_RECONCILIATION")

    def test_inflight_status_inspect_agree_without_effect_file(self):
        path = self.args[2] / (hashlib.sha256(self.ident.encode()).hexdigest() + ".txt")
        path.write_text("Synthetic existing effect")
        with self.open_native() as m:
            self.execute(m, self.grant())
            path.unlink()
            self.assertEqual(m.status(self.ident)["next_action"], "MANUAL_RECONCILIATION")
            self.assertEqual(m.inspect(self.ident)["next_action"], "MANUAL_RECONCILIATION")


class DocumentedAgentFlow(unittest.TestCase):
    """The documented 'Connecting an agent' flow works end to end through the CLI."""

    def test_cli_scenario_effects_one(self):
        d = Deployment("doc-chain")
        self.addCleanup(d.close)
        self.assertEqual(d.call({"op": "status", "id": IDENT})["next_action"], "PLAN")
        self.assertEqual(d.call({"op": "plan", "id": IDENT, "note": NOTE, "evidence": EV})["state"], "PENDING")
        r = d.call({"op": "execute", "id": IDENT, "note": NOTE, "evidence": EV,
                    "received_at": "2026-12-26T13:00:00+00:00"})
        self.assertEqual(r["execution_result"]["checks"], ["NO_GRANT"])
        g, issued = d.grant(IDENT, NOTE, EV)
        obj = d.call({"op": "execute", "id": IDENT, "note": NOTE, "evidence": EV, "received_at": issued,
                      "grant": json.loads(g)})
        self.assertEqual(obj["execution_result"]["checks"], ["INVALID_GRANT_FORMAT"])
        p = subprocess.run(
            [sys.executable, "-m", "pos_agent_memory", "grant", str(d.root), "g-2", IDENT, NOTE, EV, "-"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        gd = json.loads(p.stdout)
        q = {"op": "execute", "id": IDENT, "note": NOTE, "evidence": EV, "received_at": gd["issued_at"],
             "grant": gd["grant"]}
        r = d.call(q)
        self.assertEqual((r["execution_verdict"], r["state"]), ("ACT_NOW", "DONE"))
        r = d.call(q)
        self.assertEqual((r["execution_verdict"], r["next_action"]), ("SILENCE", "RETURN_STORED_RESULT"))
        self.assertEqual(len(d.effects()), 1)

    def test_init_refuses_existing(self):
        d = Deployment("doc-chain-2")
        self.addCleanup(d.close)
        p = subprocess.run([sys.executable, "-m", "pos_agent_memory", "init", str(d.root)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(p.stdout)["reason"], "DEPLOYMENT_EXISTS")


class Docs032(unittest.TestCase):
    def test_connecting_section_in_three_languages(self):
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Connecting an agent", en)
        for needle in ("open_native", "serve-witness", "JSON **string**", "received_at", "issued_at",
                       "authorises_execution"):
            self.assertIn(needle, en)
        self.assertIn("## Podłączanie agenta", (ROOT / "README_PL.md").read_text(encoding="utf-8"))
        self.assertIn("## Conectar un agente", (ROOT / "README_ES.md").read_text(encoding="utf-8"))
        for f in ("README.md", "SECURITY.md"):
            text = (ROOT / f).read_text(encoding="utf-8")
            self.assertIn("separate OS user", text)
            self.assertIn("operator key", text)

    def test_version_032(self):
        import pos_agent_memory

        self.assertEqual(pos_agent_memory.__version__, "0.3.4")


if __name__ == "__main__":
    unittest.main()
