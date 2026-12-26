# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Runnable demo: PLAN -> WAIT, NO GRANT -> REJECT, signed grant -> ACT_NOW, restart -> SILENCE, EFFECTS 1.

Everything is synthetic and lives in a temporary directory that is deleted at the end.
Keys are generated for the run and never written anywhere permanent.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .gate import ReferenceGate
from .keys import KeyRegistry, Role, Signer
from .memory import AgentMemory, AnchoredMemory, Blocked, NativeMemory, now, params_for
from .native import dispatch
from .witness import Client, provision, pub

IDENT = "operation-022"
NOTE = "Synthetic local note"
EVIDENCE = "Owner approved exact synthetic note"
RESULT_SHA = hashlib.sha256(NOTE.encode()).hexdigest()


def _start_witness(db: Path, key: Path) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-m", "pos_agent_memory.witness", "serve", str(db), str(key), "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = proc.stdout.readline() if proc.stdout else ""
    if not line:
        raise RuntimeError("Witness failed to start")
    proc.port = int(line)  # type: ignore[attr-defined]
    return proc


def run_demo(out=print) -> dict:
    summary: dict = {}
    with tempfile.TemporaryDirectory(prefix="pos-agent-memory-") as d:
        root = Path(d)
        local = root / "agent"
        local.mkdir()
        remote = root / "witness"
        remote.mkdir()
        state_key, operator = Signer(), Signer()
        client_key = Ed25519PrivateKey.generate()
        t = now()
        chain = "demo-agent-memory-030"
        reg = KeyRegistry()
        reg.add_signer(state_key, valid_from=t - timedelta(minutes=1), roles={Role.STATE})
        reg.add_signer(operator, valid_from=t - timedelta(minutes=1), roles={Role.GRANT})
        gate = ReferenceGate(state_key, reg, chain)
        args = (local / "memory.sqlite3", local / "witness.head", local / "effects", state_key, reg, chain)
        with contextlib.closing(AgentMemory.initialize(*args)):
            pass
        old_db, old_witness = args[0].read_bytes(), args[1].read_bytes()
        pin = provision(remote / "head.db", remote / "key", chain, pub(client_key), old_witness.decode())
        proc = _start_witness(remote / "head.db", remote / "key")
        try:
            client = Client(proc.port, chain, client_key, pin)  # type: ignore[attr-defined]
            grant = gate.issue_grant(
                operator,
                grant_id="demo-grant-030",
                limits=params_for(IDENT, NOTE, EVIDENCE),
                issued_at=t,
                expires_at=t + timedelta(minutes=3),
            )
            out("PoS Agent Memory demo (LAB) - gate: " + gate.label)

            def call(m, q):
                return json.loads(dispatch(m, json.dumps(q)))

            out(f"INITIAL HEAD: {client.read()}")
            with contextlib.closing(NativeMemory(*args, client)) as m:
                r = call(m, {"op": "plan", "id": IDENT, "note": NOTE, "evidence": EVIDENCE})
                summary["plan"] = (r["state"], r["next_action"])
                out(f"PLAN: {r['state']} -> next action {r['next_action']} (verdict WAIT)")
                r = call(m, {"op": "status", "id": IDENT})
                out(f"STATUS: {r['state']} / {r['next_action']}")
                q = {"op": "execute", "id": IDENT, "note": NOTE, "evidence": EVIDENCE, "received_at": t.isoformat()}
                r = call(m, q)
                summary["no_grant"] = r["pos_verdict"]
                out(f"NO GRANT: {r['pos_verdict']} (checks: {', '.join(r['execution_result']['checks'])})")
                q["grant"] = grant
                r = call(m, q)
                summary["granted"] = r["pos_verdict"]
                summary["result"] = r["execution_result"].get("result")
                out(f"SIGNED OPERATOR GRANT: {r['pos_verdict']} -> state {r['execution_result'].get('state')}")
                out(f"RESULT SHA256 (sha256 of the note bytes): {summary['result']}")
            out("RESTART: memory closed and re-opened from disk")
            with contextlib.closing(NativeMemory(*args, client)) as m:
                r = call(m, {"op": "status", "id": IDENT})
                summary["restart"] = r["state"]
                out(f"AFTER RESTART: {r['state']} -> next action {r['next_action']}")
                r = call(m, q)
                summary["replay"] = r["execution_verdict"]
                out(
                    f"RESTART + REPLAY: {r['execution_verdict']} (gate not asked again, pos_verdict={r['pos_verdict']})"
                )
                r = call(m, {"op": "inspect", "id": IDENT})
                summary["inspect"] = r["observation"]
                out(f"INSPECT (read-only): {r['observation']}")
            head = client.read()
            out(f"LATEST HEAD: {head}")
            summary["head_revision"] = head[0]
            args[0].write_bytes(old_db)
            args[1].write_bytes(old_witness)
            try:
                with contextlib.closing(AnchoredMemory(*args, client)):
                    pass
            except Blocked as e:
                summary["rollback"] = "BLOCKED"
                out(f"JOINT LOCAL ROLLBACK: BLOCKED ({e})")
            else:
                summary["rollback"] = "NOT BLOCKED"
                out("JOINT LOCAL ROLLBACK: NOT BLOCKED")
            effects = len(list(args[2].glob("*.txt")))
            summary["effects"] = effects
            out(f"EFFECTS: {effects}")
            out("LAB PASS; physical witness host NOT_TESTED; production NO-GO")
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.communicate(timeout=10)
    return summary


def main() -> int:
    s = run_demo()
    ok = (
        s.get("plan") == ("PENDING", "AWAIT_OPERATOR_GRANT")
        and s.get("no_grant") == "REJECT"
        and s.get("granted") == "ACT_NOW"
        and s.get("replay") == "SILENCE"
        and s.get("effects") == 1
        and s.get("rollback") == "BLOCKED"
        and s.get("result") == RESULT_SHA
        and s.get("inspect") == "MATCH"
    )
    return 0 if ok else 1
