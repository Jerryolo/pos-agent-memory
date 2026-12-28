# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Agent Memory behind a gate: signed SQLite state, local witness, optional external witness.

Trusted local LAB executor only. The only effect is a disposable synthetic local
note file. Authorization comes from a Gate (see gate.py); the memory itself never
approves anything.

Lifecycle of one operation id:

    UNKNOWN --plan--> PENDING --gate ACT_NOW--> IN_FLIGHT --effect verified--> DONE
    PENDING --no grant / bad grant--> PENDING (REJECT)
    IN_FLIGHT --anything--> IN_FLIGHT (WAIT, manual reconciliation, never retried)
    DONE --replay--> DONE (SILENCE, stored result returned)
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ._safefile import check_effects_dir, create_exclusive, verify_created
from .canonical import canonical, digest, loads_strict, sha256_text
from .errors import Blocked
from .gate import ACTION, AGENT, Gate, GateRequest, ReferenceGate, Verdict, effect_name
from .keys import KeyRegistry, Signer
from .witness import WitnessError

__all__ = ["AgentMemory", "AnchoredMemory", "NativeMemory", "Blocked", "now", "params_for"]


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def params_for(ident: str, note: str, evidence: str) -> dict[str, str]:
    """Validate inputs and build the exact parameter set a grant must be bound to."""
    if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", ident):
        raise Blocked("Invalid stable operation ID")
    if (
        not isinstance(note, str)
        or not note
        or len(note) > 1024
        or not isinstance(evidence, str)
        or not evidence
        or len(evidence) > 4096
    ):
        raise Blocked("Invalid note/evidence")
    evidence_hash = "sha256:" + hashlib.sha256(evidence.encode()).hexdigest()
    return {"operation_id": ident, "note": note, "evidence_hash": evidence_hash}


def syncdir(p: Path) -> None:
    if os.name != "nt":
        fd = os.open(p, os.O_RDONLY)
        os.fsync(fd)
        os.close(fd)


def replace_file(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".witness-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        syncdir(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class AgentMemory:
    """Signed operational memory guarded by a local witness file and a Gate.

    Detects edits and a rollback of the database alone. Rolling back the database
    AND the local witness file together is a known, documented limit (see
    AnchoredMemory for the external witness that blocks it).
    """

    def __init__(
        self,
        db: str | Path,
        witness: str | Path,
        effects: str | Path,
        signer: Signer,
        registry: KeyRegistry,
        chain_id: str,
        gate: Gate | None = None,
    ) -> None:
        self.path = Path(db).resolve()
        self.witness = Path(witness).resolve()
        self.effects = Path(effects).resolve()
        self.signer = signer
        self.registry = registry
        self.chain_id = chain_id
        self.gate: Gate = gate if gate is not None else ReferenceGate(signer, registry, chain_id)
        if not self.path.is_file() or not self.witness.is_file() or not self.effects.is_dir():
            raise Blocked("Missing memory/witness/effect directory; no automatic reset")
        try:
            self.db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=10)
        except sqlite3.Error as exc:
            raise Blocked("Memory database unreadable; no action") from exc
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            with self.tx():
                pass
        except sqlite3.Error as exc:
            self.db.close()
            raise Blocked("Memory database unreadable or corrupt; no action") from exc
        except BaseException:
            self.db.close()
            raise

    @classmethod
    def initialize(
        cls,
        db: str | Path,
        witness: str | Path,
        effects: str | Path,
        signer: Signer,
        registry: KeyRegistry,
        chain_id: str,
        gate: Gate | None = None,
    ) -> AgentMemory:
        """Create a fresh deployment. Refuses to touch any existing path."""
        # Check the caller's paths before resolving: resolve() would follow a dangling symlink.
        if any(os.path.lexists(x) for x in (db, witness, effects)):
            raise Blocked("Refuse reset or existing deployment path")
        db, witness, effects = (Path(x).resolve() for x in (db, witness, effects))
        if db == witness or os.path.lexists(db) or os.path.lexists(witness) or os.path.lexists(effects):
            raise Blocked("Refuse reset or existing deployment path")
        g: Gate = gate if gate is not None else ReferenceGate(signer, registry, chain_id)
        effects.mkdir(mode=0o700)  # owner-only since 0.3.3
        fd = create_exclusive(db)
        os.close(fd)
        with contextlib.closing(sqlite3.connect(db)) as c:
            c.execute("PRAGMA synchronous=FULL")
            c.execute("CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL, sig TEXT NOT NULL)")
            s: dict[str, Any] = {
                "chain_id": chain_id,
                "registry": registry.fingerprint(),
                "policy": g.policy_hash(),
                "revision": 0,
                "journal": g.initial_journal(),
                "grants": {},
                "tasks": {},
                "effects": str(effects),
                "witness": str(witness),
            }
            raw = canonical(s)
            c.execute("INSERT INTO state VALUES(1,?,?)", (raw, signer.sign(raw.encode())))
            c.commit()
        replace_file(witness, digest(s).encode())
        return cls(db, witness, effects, signer, registry, chain_id, g)

    def close(self) -> None:
        self.db.close()

    # ---- verified transactions ---------------------------------------
    def _load_verified(self) -> tuple[dict[str, Any], str, int]:
        row = self.db.execute("SELECT body,sig FROM state WHERE id=1").fetchone()
        if row is None or not self.registry.verify(self.signer.key_id, row[0].encode(), row[1]):
            raise Blocked("Invalid signed memory")
        s = loads_strict(row[0])
        old = digest(s)
        if (
            s["chain_id"] != self.chain_id
            or s["registry"] != self.registry.fingerprint()
            or s["policy"] != self.gate.policy_hash()
            or s["effects"] != str(self.effects)
            or s["witness"] != str(self.witness)
        ):
            raise Blocked("Wrong deployment or policy")
        return s, old, s["revision"]

    @contextlib.contextmanager
    def tx(self):
        try:
            self.db.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            raise Blocked("Memory database error; no action") from exc
        try:
            s, old, _rev = self._load_verified()
            if self.witness.read_text() != old:
                raise Blocked("Rollback or interrupted witness commit; manual recovery required")
            self.ledger(s)
            yield s
            if digest(s) != old:
                s["revision"] += 1
                self.ledger(s)
                raw = canonical(s)
                self.db.execute("UPDATE state SET body=?,sig=? WHERE id=1", (raw, self.signer.sign(raw.encode())))
                # Witness first, while SQLite write lock held. Crash between the two => mismatch, fail closed.
                replace_file(self.witness, digest(s).encode())
            self.db.execute("COMMIT")
        except sqlite3.Error as exc:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise Blocked("Memory database error; no action") from exc
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def ledger(self, s: dict[str, Any]) -> JournalView:
        """Verify the decision journal and cross-bind every reserved task to one ACT_NOW record."""
        records = self.gate.verify_journal(s["journal"], s["grants"])
        by_hash = {r["record_hash"]: r for r in records}
        allowed = {r["record_hash"] for r in records if r.get("verdict") == "ACT_NOW"}
        linked: set[str] = set()
        for ident, t in s["tasks"].items():
            if t["params"]["operation_id"] != ident:
                raise Blocked("Task identity mismatch")
            if t["state"] == "PENDING":
                if t["record_hash"] is not None or t["result"] is not None or t["checkpoint"] != "PLANNED":
                    raise Blocked("Invalid pending task")
                continue
            r = by_hash.get(t["record_hash"])
            if (
                not r
                or r.get("verdict") != "ACT_NOW"
                or r.get("operation_id") != ident
                or r.get("params_hash") != sha256_text(canonical(t["params"]))
                or r.get("action") != ACTION
                or t["state"] not in ("IN_FLIGHT", "DONE")
                or r["record_hash"] in linked
            ):
                raise Blocked("Task/decision binding mismatch")
            linked.add(r["record_hash"])
        if allowed != linked:
            raise Blocked("Unlinked ACT_NOW record")
        return JournalView(records)

    # ---- reads --------------------------------------------------------
    def status(self, ident: str | None = None) -> Any:
        with self.tx() as s:
            if ident is None:
                return json.loads(canonical(s["tasks"]))
            t = s["tasks"].get(ident)
            return {"verdict": "WAIT" if not t or t["state"] == "IN_FLIGHT" else "SILENCE", "task": t}

    def plan(self, ident: str, note: str, evidence: str) -> dict[str, Any]:
        p = params_for(ident, note, evidence)
        with self.tx() as s:
            t = s["tasks"].get(ident)
            if t is not None and t["params"] != p:
                raise Blocked("Same ID different parameters")
            if t is None:
                t = {"state": "PENDING", "params": p, "checkpoint": "PLANNED", "record_hash": None, "result": None}
                s["tasks"][ident] = t
            return {"verdict": "SILENCE" if t["state"] == "DONE" else "WAIT", "task": t}

    # ---- execution ----------------------------------------------------
    def execute(
        self,
        ident: str,
        note: str,
        evidence: str,
        received_at: datetime,
        grant_json: str | None,
        *,
        _lab_crash: str | None = None,
    ) -> dict[str, Any]:
        """Ask the gate, and only on ACT_NOW reserve, perform and verify the synthetic effect."""
        p = params_for(ident, note, evidence)
        with self.tx() as s:
            t = s["tasks"].get(ident)
            if t:
                if t["params"] != p:
                    return {"verdict": "REJECT", "reason": "Same ID different parameters"}
                if t["state"] != "PENDING":
                    # DONE -> SILENCE, IN_FLIGHT -> WAIT. The gate is not asked again.
                    return {"verdict": "SILENCE" if t["state"] == "DONE" else "WAIT", "task": t}
            else:
                s["tasks"][ident] = {
                    "state": "PENDING",
                    "params": p,
                    "checkpoint": "PLANNED",
                    "record_hash": None,
                    "result": None,
                }
            moment = now()
            used = {
                r.get("grant_hash")
                for r in self.ledger(s).records
                if r.get("verdict") == "ACT_NOW" and r.get("grant_hash")
            }
            request = GateRequest(ident, ACTION, AGENT, self.chain_id, p, received_at)
            d = self.gate.evaluate(request, grant_json, now=moment, used_grants=used)
            if d.grant_hash and d.grant is not None and isinstance(grant_json, str):
                s["grants"][d.grant_hash] = grant_json
            s["journal"], record_hash = self.gate.append_decision(s["journal"], request, d, now=moment)
            if not d.allowed:
                return {"verdict": d.verdict.value, "checks": list(d.checks), "record_hash": record_hash}
            s["tasks"][ident] = {
                "state": "IN_FLIGHT",
                "params": p,
                "checkpoint": "PRE_EFFECT",
                "record_hash": record_hash,
                "result": None,
            }
        # Durable reservation and signed decision committed before effect.
        if _lab_crash == "before":
            os._exit(71)
        if not self.gate.still_valid(d, now=now()):
            return {"verdict": "WAIT", "reason": "Expired or changed after reservation"}
        path = self.effects / effect_name(ident)
        try:
            fd = create_exclusive(path, effects=self.effects)
            with os.fdopen(fd, "wb") as f:
                f.write(note.encode())
                f.flush()
                os.fsync(f.fileno())
                verify_created(path, f.fileno(), check_effects_dir(self.effects, path))
            syncdir(path.parent)
        except OSError:
            return {"verdict": "WAIT", "reason": "Effect uncertain; no retry"}
        if _lab_crash == "after":
            os._exit(72)
        with self.tx() as s:
            t = s["tasks"][ident]
            if t["state"] != "IN_FLIGHT" or t["record_hash"] != record_hash:
                raise Blocked("Completion binding failed")
            result = hashlib.sha256(path.read_bytes()).hexdigest()
            if result != hashlib.sha256(note.encode()).hexdigest():
                raise Blocked("Effect post-verification failed")
            t.update(state="DONE", checkpoint="POST_VERIFY", result={"sha256": result})
        return {"verdict": "ACT_NOW", "state": "DONE", "record_hash": record_hash, "result": result}


class JournalView:
    """Read-only snapshot of verified journal records (a fresh object on every call)."""

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.records = [dict(r) for r in records]


class AnchoredMemory(AgentMemory):
    """AgentMemory plus an external monotonic witness (v0.2.2 behaviour).

    Before every transaction the local (revision, head) must equal the witness
    head; every change advances the witness with compare-and-swap BEFORE the local
    commit and before any effect. A joint rollback of the database and the local
    witness file is therefore BLOCKED, unless the witness itself is rolled back
    too (documented residual limit).
    """

    def __init__(self, db, witness, effects, signer, registry, chain_id, client, gate: Gate | None = None) -> None:
        if client.chain != chain_id:
            raise Blocked("Witness chain mismatch")
        self.external = client
        super().__init__(db, witness, effects, signer, registry, chain_id, gate)

    @classmethod
    def initialize(cls, *args: Any, **kw: Any) -> Any:
        raise Blocked("Explicit fresh deployment enrollment required; never automatic")

    @contextlib.contextmanager
    def tx(self):
        try:
            self.db.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            raise Blocked("Memory database error; no action") from exc
        try:
            s, old, rev = self._load_verified()
            if self.witness.read_text() != old:
                raise Blocked("Local witness mismatch")
            self.ledger(s)
            if self.external.read() != (rev, old):
                raise Blocked("Independent head mismatch; no rollback recovery or action")
            yield s
            if digest(s) != old:
                s["revision"] = rev + 1
                self.ledger(s)
                raw = canonical(s)
                new = digest(s)
                self.db.execute("UPDATE state SET body=?,sig=? WHERE id=1", (raw, self.signer.sign(raw.encode())))
                # CAS commits on authority BEFORE local commit and before any effect.
                self.external.advance(rev, old, rev + 1, new)
                replace_file(self.witness, new.encode())
            self.db.execute("COMMIT")
        except sqlite3.Error as exc:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise Blocked("Memory database error; no action") from exc
        except BaseException as e:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            if isinstance(e, WitnessError):
                raise Blocked("Independent witness unavailable or refused; no action") from e
            raise


NEXT_ACTION = {
    "UNKNOWN": "PLAN",
    "PENDING": "AWAIT_OPERATOR_GRANT",
    "IN_FLIGHT": "MANUAL_RECONCILIATION",
    "DONE": "RETURN_STORED_RESULT",
}


def describe(task: dict[str, Any] | None) -> dict[str, Any]:
    state = task["state"] if task else "UNKNOWN"
    if state not in NEXT_ACTION:
        raise Blocked("Unknown task state")
    return {
        "state": state,
        "next_action": NEXT_ACTION[state],
        "authorises_execution": False,
        "task": task,
        "pos_verdict": None,
    }


class NativeMemory(AnchoredMemory):
    """Agent-facing facade (v0.2.3). Default strict mode; optional exact-state memo within one transaction.

    The memo never caches a witness response, a signature check of a different
    state, or anything across transactions. Only a second construction of the
    same verified journal inside one transaction can reuse the earlier check,
    and it still returns a fresh JournalView.
    """

    def __init__(self, *args: Any, memo: bool = False, **kwargs: Any) -> None:
        if type(memo) is not bool:
            raise TypeError("memo must be bool")
        self.memo = memo
        self._verified: Any = None
        self._in_scope = False
        self.full_checks = 0
        self.memo_hits = 0
        super().__init__(*args, **kwargs)

    @contextlib.contextmanager
    def tx(self):
        if self._in_scope:
            raise Blocked("Nested native transaction")
        self._in_scope = True
        self._verified = None
        try:
            with super().tx() as s:
                yield s
        finally:
            self._verified = None
            self._in_scope = False

    def ledger(self, s: dict[str, Any]) -> JournalView:
        if not (self.memo and self._in_scope):
            self.full_checks += 1
            return super().ledger(s)
        key = (canonical(s), self.registry.metadata(), self.gate.policy_hash(), self.chain_id, self.signer.key_id)
        if self._verified is not None and self._verified[0] == key:
            self.memo_hits += 1
            return JournalView(self._verified[1])
        self.full_checks += 1
        view = super().ledger(s)
        self._verified = (key, view.records)
        return JournalView(view.records)

    def status(self, ident: str | None = None) -> Any:
        with self.tx() as s:
            if ident is None:
                return {
                    "tasks": {k: describe(v) for k, v in s["tasks"].items()},
                    "authorises_execution": False,
                    "pos_verdict": None,
                }
            return describe(s["tasks"].get(ident))

    def search(self, prefix: str = "", limit: int = 25, after: str | None = None) -> dict[str, Any]:
        if not isinstance(prefix, str) or len(prefix) > 100 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid search options")
        if after is not None and (not isinstance(after, str) or len(after) > 100):
            raise ValueError("Invalid cursor")
        with self.tx() as s:
            ids = sorted(k for k in s["tasks"] if k.startswith(prefix) and (after is None or k > after))
            page = ids[:limit]
            return {
                "items": [{"operation_id": k, **describe(s["tasks"][k])} for k in page],
                "next_cursor": page[-1] if len(ids) > limit else None,
                "revision": s["revision"],
                "authorises_execution": False,
            }

    def inspect(self, ident: str) -> dict[str, Any]:
        """Read-only evidence observation; never marks an operation complete."""
        with self.tx() as s:
            task = s["tasks"].get(ident)
            result = describe(task)
            if not task or task["state"] not in ("IN_FLIGHT", "DONE"):
                return {**result, "observation": "NOT_APPLICABLE"}
            path = self.effects / effect_name(ident)
            expected = hashlib.sha256(task["params"]["note"].encode()).hexdigest()
            observed = None
            try:
                if path.is_symlink() or not path.is_file():
                    observation = "MISSING_OR_UNSAFE"
                else:
                    with path.open("rb") as f:
                        data = f.read(4097)
                    if len(data) > 4096:
                        observation = "UNEXPECTED_SIZE"
                    else:
                        observed = hashlib.sha256(data).hexdigest()
                        observation = "MATCH" if observed == expected else "MISMATCH"
            except OSError:
                observation = "UNREADABLE"
            if task["state"] == "IN_FLIGHT":
                # Same next action as status for IN_FLIGHT (since 0.3.2).
                result["next_action"] = NEXT_ACTION["IN_FLIGHT"]
            elif observation != "MATCH":
                result["next_action"] = "MANUAL_REVIEW"
            return {
                **result,
                "observation": observation,
                "expected_sha256": expected,
                "observed_sha256": observed,
                "automatic_recovery": False,
                "note": "Local observation only, not proof of external effect or authorisation.",
            }


_ = Verdict  # re-exported for type users
