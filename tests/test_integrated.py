# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""AgentMemory + reference gate (original integrated tests, 26; gate swapped for the reference gate)."""

import hashlib
import json
import multiprocessing as mp
import shutil
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from pos_agent_memory.gate import ACTION, AGENT, ReferenceGate
from pos_agent_memory.keys import KeyRegistry, Role, Signer
from pos_agent_memory.memory import AgentMemory as IntegratedMemory
from pos_agent_memory.memory import Blocked, now, params_for

CHAIN = "test-chain-001"
ID = "operation-001"
NOTE = "synthetic local effect"
EV = "operator approved this exact note"


def open_worker(args):
    p, secret, registry = args
    signer = Signer.from_private_bytes(secret)
    return IntegratedMemory(
        Path(p) / "db", Path(p) / "witness", Path(p) / "effects", signer, KeyRegistry.from_json_list(registry), CHAIN
    )


def worker(args, grant, stamp, crash, q=None):
    try:
        m = open_worker(args)
        try:
            out = m.execute(ID, NOTE, EV, stamp, grant, _lab_crash=crash)
        finally:
            m.close()
        if q is not None:
            q.put(out["verdict"])
    except BaseException as e:
        if q is not None:
            q.put("ERROR:" + str(e))
        else:
            raise


class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name)
        self.a = Signer()
        self.b = Signer()
        self.t = now()
        self.reg = KeyRegistry()
        self.reg.add_signer(self.a, valid_from=self.t - timedelta(hours=1), roles={Role.STATE})
        self.reg.add_signer(self.b, valid_from=self.t - timedelta(hours=1), roles={Role.GRANT})
        self.gate = ReferenceGate(self.a, self.reg, CHAIN)
        self.m = IntegratedMemory.initialize(
            self.p / "db", self.p / "witness", self.p / "effects", self.a, self.reg, CHAIN
        )

    def tearDown(self):
        self.m.close()
        self.tmp.cleanup()

    def grant(self, **kw):
        d = dict(
            grant_id="grant-0001",
            chain_id=CHAIN,
            grantee=AGENT,
            action=ACTION,
            limits=params_for(ID, NOTE, EV),
            issued_at=self.t,
            expires_at=self.t + timedelta(minutes=3),
            single_use=True,
        )
        signer = kw.pop("signer", self.b)
        d.update(kw)
        return self.gate.issue_grant(signer, **d)

    def run_action(self, g=None, **kw):
        return self.m.execute(kw.get("ident", ID), kw.get("note", NOTE), kw.get("ev", EV), kw.get("stamp", self.t), g)

    def files(self):
        return list((self.p / "effects").glob("*.txt"))

    def args(self):
        return (str(self.p), self.a.private_bytes(), self.reg.to_json_list())

    def reopen(self):
        self.m.close()
        self.m = open_worker(self.args())

    def assertRejectedNoEffect(self, verdict, expected="REJECT"):
        self.assertEqual(verdict, expected)
        self.assertFalse(self.files())

    def test_valid(self):
        self.assertEqual(self.run_action(self.grant())["verdict"], "ACT_NOW")
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.files()[0].read_text(), NOTE)

    def test_no_grant(self):
        self.assertRejectedNoEffect(self.run_action()["verdict"])

    def test_self_grant(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(signer=self.a))["verdict"])

    def test_invalid_signature(self):
        g = json.loads(self.grant())
        g["signature"] = "ed25519:" + "00" * 64
        self.assertRejectedNoEffect(self.run_action(json.dumps(g))["verdict"])

    def test_changed_note(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(), note="changed")["verdict"])

    def test_changed_id(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(), ident="operation-002")["verdict"])

    def test_changed_evidence(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(), ev="changed")["verdict"])

    def test_wrong_chain(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(chain_id="another-chain"))["verdict"])

    def test_wrong_agent(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(grantee="other-agent"))["verdict"])

    def test_wrong_action(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(action="another_action"))["verdict"])

    def test_reusable(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(single_use=False))["verdict"])

    def test_expired(self):
        t = self.t - timedelta(minutes=2)
        self.assertRejectedNoEffect(
            self.run_action(self.grant(issued_at=t, expires_at=t + timedelta(seconds=30)), stamp=t)["verdict"]
        )

    def test_stale(self):
        t = self.t - timedelta(minutes=6)
        self.assertRejectedNoEffect(self.run_action(self.grant(issued_at=t), stamp=t)["verdict"], "WAIT")

    def test_future(self):
        t = self.t + timedelta(seconds=60)
        self.assertRejectedNoEffect(self.run_action(self.grant(issued_at=t), stamp=t)["verdict"])

    def test_forged_evidence_time(self):
        self.assertRejectedNoEffect(self.run_action(self.grant(), stamp=self.t - timedelta(seconds=1))["verdict"])

    def test_restart_replay(self):
        g = self.grant()
        self.assertEqual(self.run_action(g)["verdict"], "ACT_NOW")
        self.reopen()
        self.assertEqual(self.run_action(g)["verdict"], "SILENCE")
        self.assertEqual(len(self.files()), 1)

    def test_fresh_grant_same_id(self):
        self.run_action(self.grant())
        self.assertEqual(self.run_action(self.grant(grant_id="grant-0002"))["verdict"], "SILENCE")
        self.assertEqual(len(self.files()), 1)

    def test_crash_before(self):
        self.crash("before", 71, 0)

    def test_crash_after(self):
        self.crash("after", 72, 1)

    def crash(self, when, code, count):
        g = self.grant()
        p = mp.get_context("spawn").Process(target=worker, args=(self.args(), g, self.t, when))
        p.start()
        p.join(30)
        self.assertEqual(p.exitcode, code)
        self.reopen()
        self.assertEqual(self.run_action(g)["verdict"], "WAIT")
        self.assertEqual(len(self.files()), count)

    def test_concurrent(self):
        c = mp.get_context("spawn")
        q = c.Queue()
        g = self.grant()
        ps = [c.Process(target=worker, args=(self.args(), g, self.t, None, q)) for _ in range(5)]
        for p in ps:
            p.start()
        for p in ps:
            p.join(30)
            self.assertEqual(p.exitcode, 0)
        vals = [q.get(timeout=5) for p in ps]
        self.assertEqual(vals.count("ACT_NOW"), 1)
        self.assertTrue(all(v in ("ACT_NOW", "WAIT", "SILENCE") for v in vals), vals)
        self.assertEqual(len(self.files()), 1)

    def test_tamper(self):
        self.run_action(self.grant())
        self.m.db.execute("UPDATE state SET body=replace(body,'POST_VERIFY','FAKE')")
        self.assertRaises(Blocked, self.m.status)

    def test_rollback_db(self):
        shutil.copyfile(self.p / "db", self.p / "old")
        self.run_action(self.grant())
        self.m.close()
        shutil.copyfile(self.p / "old", self.p / "db")
        self.assertRaises(Blocked, open_worker, self.args())
        self.m = sqlite3.connect(":memory:")

    def test_missing_witness(self):
        (self.p / "witness").unlink()
        self.assertRaises(Blocked, open_worker, self.args())

    def test_reset(self):
        self.assertRaises(
            Blocked,
            IntegratedMemory.initialize,
            self.p / "db",
            self.p / "witness",
            self.p / "effects",
            self.a,
            self.reg,
            CHAIN,
        )

    def test_existing_effect(self):
        (self.p / "effects" / (hashlib.sha256(ID.encode()).hexdigest() + ".txt")).write_text("existing")
        self.assertEqual(self.run_action(self.grant())["verdict"], "WAIT")
        self.assertEqual(self.files()[0].read_text(), "existing")

    def test_joint_rollback_limit(self):
        # Known residual risk: rolling back both local stores removes the evidence of completion.
        shutil.copyfile(self.p / "db", self.p / "old")
        old = (self.p / "witness").read_bytes()
        self.run_action(self.grant())
        self.m.close()
        shutil.copyfile(self.p / "old", self.p / "db")
        (self.p / "witness").write_bytes(old)
        self.m = open_worker(self.args())
        self.assertEqual(self.m.status(ID)["task"], None)
        self.assertEqual(self.run_action(self.grant())["verdict"], "WAIT")
        self.assertEqual(len(self.files()), 1)


if __name__ == "__main__":
    unittest.main()
