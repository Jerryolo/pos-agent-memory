# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""External monotonic witness tests (original 15)."""

import contextlib
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pos_agent_memory.gate import ACTION, AGENT, ReferenceGate
from pos_agent_memory.keys import KeyRegistry, Role, Signer
from pos_agent_memory.memory import AgentMemory as IntegratedMemory
from pos_agent_memory.memory import AnchoredMemory, Blocked, now, params_for
from pos_agent_memory.witness import Client, WitnessError, provision, pub


class AnchorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.local = self.root / "agent"
        self.local.mkdir()
        self.remote = self.root / "authority"
        self.remote.mkdir()
        self.a = Signer()
        self.owner = Signer()
        self.client_key = Ed25519PrivateKey.generate()
        self.t = now()
        self.chain = "anchor-test-chain"
        self.reg = KeyRegistry()
        self.reg.add_signer(self.a, valid_from=self.t - timedelta(minutes=1), roles={Role.STATE})
        self.reg.add_signer(self.owner, valid_from=self.t - timedelta(minutes=1), roles={Role.GRANT})
        self.gate = ReferenceGate(self.a, self.reg, self.chain)
        self.args = (self.local / "db", self.local / "witness", self.local / "effects", self.a, self.reg, self.chain)
        with contextlib.closing(IntegratedMemory.initialize(*self.args)):
            pass
        self.db = self.remote / "head.db"
        self.key = self.remote / "key"
        self.pin = provision(self.db, self.key, self.chain, pub(self.client_key), self.args[1].read_text())
        self.server = None
        self.addCleanup(self.stop)
        self.start()
        self.ident = "operation-022"
        self.note = "Synthetic local note"
        self.ev = "Owner approved exact synthetic note"

    def start(self):
        self.server = subprocess.Popen(
            [sys.executable, "-m", "pos_agent_memory.witness", "serve", str(self.db), str(self.key), "--port", "0"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        line = self.server.stdout.readline()
        self.assertTrue(line, "Witness failed to start")
        self.port = int(line)
        self.client = Client(self.port, self.chain, self.client_key, self.pin)

    def stop(self):
        if self.server is not None:
            if self.server.poll() is None:
                self.server.terminate()
            self.server.communicate(timeout=10)
            self.server = None

    def open(self, client=None):
        return AnchoredMemory(*self.args, client or self.client)

    def grant(self):
        return self.gate.issue_grant(
            self.owner,
            grant_id="grant-022",
            chain_id=self.chain,
            grantee=AGENT,
            action=ACTION,
            limits=params_for(self.ident, self.note, self.ev),
            issued_at=self.t,
            expires_at=self.t + timedelta(minutes=3),
            single_use=True,
        )

    def execute(self, m, grant=None):
        return m.execute(self.ident, self.note, self.ev, self.t, grant)

    def effects(self):
        return list(self.args[2].glob("*.txt"))

    def test_normal_restart(self):
        with contextlib.closing(self.open()) as m:
            self.assertEqual(self.execute(m, self.grant())["verdict"], "ACT_NOW")
        self.stop()
        self.start()
        with contextlib.closing(self.open()) as m:
            self.assertEqual(self.execute(m, self.grant())["verdict"], "SILENCE")
        self.assertEqual(len(self.effects()), 1)
        self.assertEqual(self.client.read()[0], 2)

    def test_joint_rollback_blocked(self):
        olddb = self.args[0].read_bytes()
        oldw = self.args[1].read_bytes()
        with contextlib.closing(self.open()) as m:
            self.assertEqual(self.execute(m, self.grant())["verdict"], "ACT_NOW")
        self.args[0].write_bytes(olddb)
        self.args[1].write_bytes(oldw)
        self.assertRaises(Blocked, self.open)
        self.assertEqual(len(self.effects()), 1)

    def test_no_grant(self):
        with contextlib.closing(self.open()) as m:
            self.assertEqual(self.execute(m)["verdict"], "REJECT")
        self.assertFalse(self.effects())

    def test_unavailable_before_execution(self):
        with contextlib.closing(self.open()) as m:
            self.stop()
            self.assertRaises(Blocked, self.execute, m, self.grant())
        self.assertFalse(self.effects())

    def test_unavailable_on_open(self):
        self.stop()
        self.assertRaises(Blocked, self.open)

    def test_wrong_authority_key(self):
        self.assertRaises(
            Blocked, self.open, Client(self.port, self.chain, self.client_key, pub(Ed25519PrivateKey.generate()))
        )

    def test_wrong_client_key(self):
        self.assertRaises(Blocked, self.open, Client(self.port, self.chain, Ed25519PrivateKey.generate(), self.pin))

    def test_stale_response_refused(self):
        original = self.client.exchange
        captured = []

        def save(e):
            r = original(e)
            captured.append(r)
            return r

        with patch.object(self.client, "exchange", side_effect=save):
            self.client.read()
        with patch.object(self.client, "exchange", return_value=captured[0]):
            self.assertRaises(WitnessError, self.client.read)

    def test_cas_conflict(self):
        r, h = self.client.read()
        new = "a" * 64
        self.client.advance(r, h, r + 1, new)
        self.assertRaises(WitnessError, self.client.advance, r, h, r + 1, "b" * 64)
        self.assertEqual(self.client.read(), (r + 1, new))

    def test_concurrent_cas(self):
        r, h = self.client.read()

        def advance(x):
            try:
                self.client.advance(r, h, r + 1, x * 64)
                return True
            except WitnessError:
                return False

        with ThreadPoolExecutor(max_workers=4) as e:
            self.assertEqual(sum(e.map(advance, "abcd")), 1)

    def test_lost_ack_blocks_effect(self):
        with contextlib.closing(self.open()) as m:
            orig = self.client.advance

            def lost(*a):
                orig(*a)
                raise WitnessError("LAB response lost")

            with patch.object(self.client, "advance", side_effect=lost):
                self.assertRaises(Blocked, self.execute, m, self.grant())
        self.assertFalse(self.effects())
        self.assertRaises(Blocked, self.open)

    def test_missing_authority_db_no_recreate(self):
        self.stop()
        self.db.unlink()
        self.assertRaises((WitnessError, OSError), self.client.read)
        self.assertFalse(self.db.exists())

    def test_no_reset(self):
        self.assertRaises(
            WitnessError, provision, self.db, self.key, self.chain, pub(self.client_key), self.args[1].read_text()
        )

    def test_local_commit_failure(self):
        with contextlib.closing(self.open()) as m:
            with patch("pos_agent_memory.memory.replace_file", side_effect=OSError("LAB disk failure")):
                self.assertRaises(OSError, self.execute, m, self.grant())
        self.assertFalse(self.effects())
        self.assertRaises(Blocked, self.open)

    def test_authority_rollback_residual_limit(self):
        # Explicit characterization, NOT a security pass against authority rollback.
        olddb = self.args[0].read_bytes()
        oldw = self.args[1].read_bytes()
        oldremote = self.db.read_bytes()
        with contextlib.closing(self.open()) as m:
            self.execute(m, self.grant())
        self.stop()
        self.args[0].write_bytes(olddb)
        self.args[1].write_bytes(oldw)
        self.db.write_bytes(oldremote)
        self.start()
        with contextlib.closing(self.open()) as m:
            self.assertIsNone(m.status(self.ident)["task"])
        self.assertEqual(len(self.effects()), 1)


if __name__ == "__main__":
    unittest.main()
