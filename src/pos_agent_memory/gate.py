# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Gate interface and a clearly labelled REFERENCE gate for tests and the demo.

The memory never decides authorization itself. It asks a gate that implements
the Gate protocol and acts only on the returned verdict:

* ACT_NOW  - the gate authorized exactly this operation; the memory may act once.
* WAIT     - not now (for example stale evidence); nothing happens.
* REJECT   - refused (no grant, bad signature, wrong binding, expired...).
* SILENCE  - nothing to do (used by the memory for an already finished operation).

ReferenceGate is a small Ed25519 grant checker written for this repository. It is
NOT Proof-of-Silence and it is not a production gate. The commercial
Proof-of-Silence engine (https://neonai.shop) is private and is not included.
See pos_agent_memory.adapters for how an external gate can be plugged in.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from .canonical import canonical, digest, is_nfc, loads_strict, sha256_text
from .errors import Blocked
from .keys import KeyRegistry, Role, Signer

ACTION = "record_note"
AGENT = "hgi-lab-agent"
MAX_EVIDENCE_AGE = timedelta(minutes=5)
MAX_GRANT_BYTES = 32768
JOURNAL_FORMAT = "pos-agent-memory-journal-1"

GRANT_FIELDS = {
    "format",
    "grant_id",
    "chain_id",
    "grantee",
    "action",
    "limits",
    "issued_at",
    "expires_at",
    "single_use",
    "signer",
    "signature",
}


class Verdict(str, Enum):
    ACT_NOW = "ACT_NOW"
    WAIT = "WAIT"
    REJECT = "REJECT"
    SILENCE = "SILENCE"


@dataclass
class Decision:
    """What a gate returns for one execution attempt."""

    verdict: Verdict
    checks: list[str] = field(default_factory=list)
    grant_hash: str | None = None
    grant: dict[str, Any] | None = None

    @property
    def allowed(self) -> bool:
        return self.verdict is Verdict.ACT_NOW


@dataclass(frozen=True)
class GateRequest:
    operation_id: str
    action: str
    agent_id: str
    chain_id: str
    params: dict[str, str]
    received_at: datetime


@runtime_checkable
class Gate(Protocol):
    """Minimal contract between Agent Memory and an authorization gate.

    policy_hash()        identifies the gate policy; stored in the signed memory state.
    evaluate()           decides one attempt and returns a Decision.
    still_valid()        re-checks, just before the effect, that an ACT_NOW decision
                         is still usable (grant not expired, evidence not stale).
    append_decision()    appends a signed decision record to the journal and returns
                         (new_journal, record_hash).
    verify_journal()     verifies the whole journal and returns its records.
    """

    def policy_hash(self) -> str: ...

    def evaluate(
        self, request: GateRequest, grant_json: str | None, *, now: datetime, used_grants: set[str]
    ) -> Decision: ...

    def still_valid(self, decision: Decision, *, now: datetime) -> bool: ...

    def append_decision(
        self, journal: str, request: GateRequest, decision: Decision, *, now: datetime
    ) -> tuple[str, str]: ...

    def verify_journal(self, journal: str, grants: dict[str, str]) -> list[dict[str, Any]]: ...

    def initial_journal(self) -> str: ...


def parse_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp must be a string")
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("timezone required")
    return t.astimezone(timezone.utc)


def _walk_strings(value: Any) -> bool:
    if isinstance(value, str):
        return is_nfc(value)
    if isinstance(value, dict):
        return all(is_nfc(k) and _walk_strings(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_walk_strings(v) for v in value)
    return True


class ReferenceGate:
    """REFERENCE / MOCK GATE for tests and the demo. Not Proof-of-Silence.

    Rules (deliberately simple and explicit):
    * no grant                                   -> REJECT (NO_GRANT)
    * grant JSON invalid, ambiguous or non-NFC   -> REJECT
    * signature not from a registered GRANT key  -> REJECT (includes self-issued grants)
    * grant bound to another chain/agent/action  -> REJECT
    * grant limits differ from the exact params  -> REJECT
    * grant not single-use, or already used      -> REJECT
    * received_at differs from grant issued_at   -> REJECT
    * issued_at in the future                    -> REJECT
    * grant expired                              -> REJECT
    * evidence older than 5 minutes              -> WAIT
    * otherwise                                  -> ACT_NOW

    Decision records are hash-chained and signed by the memory's STATE key.
    """

    label = "REFERENCE GATE (test/demo only, not Proof-of-Silence)"

    def __init__(
        self,
        signer: Signer,
        registry: KeyRegistry,
        chain_id: str,
        *,
        agent_id: str = AGENT,
        action: str = ACTION,
        max_evidence_age: timedelta = MAX_EVIDENCE_AGE,
    ) -> None:
        self.signer = signer
        self.registry = registry
        self.chain_id = chain_id
        self.agent_id = agent_id
        self.action = action
        self.max_evidence_age = max_evidence_age

    # ---- policy -------------------------------------------------------
    def policy_hash(self) -> str:
        return digest(
            {
                "gate": "reference-gate-1",
                "action": self.action,
                "agent": self.agent_id,
                "allowed_origins": ["operator"],
                "max_evidence_age_s": int(self.max_evidence_age.total_seconds()),
            }
        )

    # ---- grants (operator side) --------------------------------------
    def issue_grant(
        self,
        operator: Signer,
        *,
        grant_id: str,
        limits: dict[str, str],
        issued_at: datetime,
        expires_at: datetime,
        single_use: bool = True,
        chain_id: str | None = None,
        grantee: str | None = None,
        action: str | None = None,
    ) -> str:
        """Sign a grant with an operator key. Lab helper standing in for the human approval step."""
        body = {
            "format": "pos-agent-memory-grant-1",
            "grant_id": grant_id,
            "chain_id": chain_id or self.chain_id,
            "grantee": grantee or self.agent_id,
            "action": action or self.action,
            "limits": limits,
            "issued_at": issued_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "single_use": single_use,
            "signer": operator.key_id,
        }
        if not _walk_strings(body):
            raise ValueError("Grant text must be Unicode NFC")
        body["signature"] = operator.sign(canonical(body).encode("utf-8"))
        return canonical(body)

    # ---- evaluation ---------------------------------------------------
    def evaluate(
        self, request: GateRequest, grant_json: str | None, *, now: datetime, used_grants: set[str]
    ) -> Decision:
        if grant_json is None:
            return Decision(Verdict.REJECT, ["NO_GRANT"])
        if not isinstance(grant_json, str) or len(grant_json) > MAX_GRANT_BYTES:
            return Decision(Verdict.REJECT, ["INVALID_GRANT_FORMAT"])
        try:
            g = loads_strict(grant_json)
        except (ValueError, TypeError, RecursionError):
            return Decision(Verdict.REJECT, ["INVALID_GRANT_JSON"])
        if not isinstance(g, dict) or set(g) != GRANT_FIELDS or not _walk_strings(g):
            return Decision(Verdict.REJECT, ["INVALID_GRANT_FIELDS"])
        limits = g["limits"]
        if not isinstance(limits, dict) or any(type(v) is not str for v in limits.values()):
            return Decision(Verdict.REJECT, ["INVALID_GRANT_LIMITS"])
        try:
            issued, expires = parse_time(g["issued_at"]), parse_time(g["expires_at"])
        except ValueError:
            return Decision(Verdict.REJECT, ["INVALID_GRANT_TIME"])
        unsigned = {k: v for k, v in g.items() if k != "signature"}
        signer_id = g["signer"]
        if (
            not isinstance(signer_id, str)
            or not self.registry.has_role(signer_id, Role.GRANT, issued)
            or not self.registry.verify(signer_id, canonical(unsigned).encode("utf-8"), g["signature"], Role.GRANT)
        ):
            return Decision(Verdict.REJECT, ["GRANT_SIGNATURE_OR_ROLE"])
        grant_hash = digest(g)
        checks = ["GRANT_SIGNATURE_OK"]
        if g["chain_id"] != request.chain_id:
            return Decision(Verdict.REJECT, checks + ["CHAIN_MISMATCH"], grant_hash, g)
        if g["grantee"] != request.agent_id:
            return Decision(Verdict.REJECT, checks + ["GRANTEE_MISMATCH"], grant_hash, g)
        if g["action"] != request.action:
            return Decision(Verdict.REJECT, checks + ["ACTION_MISMATCH"], grant_hash, g)
        if limits != request.params:
            return Decision(Verdict.REJECT, checks + ["LIMITS_MISMATCH"], grant_hash, g)
        if g["single_use"] is not True:
            return Decision(Verdict.REJECT, checks + ["NOT_SINGLE_USE"], grant_hash, g)
        if grant_hash in used_grants:
            return Decision(Verdict.REJECT, checks + ["GRANT_ALREADY_USED"], grant_hash, g)
        if request.received_at != issued:
            return Decision(Verdict.REJECT, checks + ["EVIDENCE_TIME_MISMATCH"], grant_hash, g)
        if issued > now:
            return Decision(Verdict.REJECT, checks + ["ISSUED_IN_FUTURE"], grant_hash, g)
        if now >= expires:
            return Decision(Verdict.REJECT, checks + ["GRANT_EXPIRED"], grant_hash, g)
        if now - issued > self.max_evidence_age:
            return Decision(Verdict.WAIT, checks + ["EVIDENCE_STALE"], grant_hash, g)
        return Decision(Verdict.ACT_NOW, checks + ["GRANT_BOUND", "FIRST_USE"], grant_hash, g)

    def still_valid(self, decision: Decision, *, now: datetime) -> bool:
        g = decision.grant
        if not decision.allowed or g is None:
            return False
        issued, expires = parse_time(g["issued_at"]), parse_time(g["expires_at"])
        return now < expires and now - issued <= self.max_evidence_age

    # ---- journal ------------------------------------------------------
    def initial_journal(self) -> str:
        """A signed genesis record so every deployment journal has a verifiable start."""
        body = {
            "format": JOURNAL_FORMAT,
            "seq": 1,
            "previous": "0" * 64,
            "chain_id": self.chain_id,
            "operation_id": None,
            "action": "genesis",
            "params_hash": None,
            "verdict": "GENESIS",
            "checks": [],
            "grant_hash": None,
            "decided_at": None,
            "signer": self.signer.key_id,
        }
        body["record_hash"] = "sha256:" + sha256_text(canonical(body))
        body["signature"] = self.signer.sign(body["record_hash"].encode("ascii"))
        return canonical(body)

    def append_decision(
        self, journal: str, request: GateRequest, decision: Decision, *, now: datetime
    ) -> tuple[str, str]:
        records = self._load(journal)
        if not records:
            raise Blocked("Decision journal has no genesis record")
        prev = records[-1]["record_hash"]
        body = {
            "format": JOURNAL_FORMAT,
            "seq": len(records) + 1,
            "previous": prev,
            "chain_id": request.chain_id,
            "operation_id": request.operation_id,
            "action": request.action,
            "params_hash": sha256_text(canonical(request.params)),
            "verdict": decision.verdict.value,
            "checks": list(decision.checks),
            "grant_hash": decision.grant_hash,
            "decided_at": now.isoformat(),
            "signer": self.signer.key_id,
        }
        body["record_hash"] = "sha256:" + sha256_text(canonical(body))
        body["signature"] = self.signer.sign(body["record_hash"].encode("ascii"))
        records.append(body)
        return "\n".join(canonical(r) for r in records), body["record_hash"]

    def _load(self, journal: str) -> list[dict[str, Any]]:
        records = []
        for line in journal.splitlines():
            if line.strip():
                records.append(loads_strict(line))
        return records

    def verify_journal(self, journal: str, grants: dict[str, str]) -> list[dict[str, Any]]:
        try:
            records = self._load(journal)
        except (ValueError, TypeError) as exc:
            raise Blocked("Decision journal unreadable") from exc
        prev = "0" * 64
        if not records or not isinstance(records[0], dict) or records[0].get("verdict") != "GENESIS":
            raise Blocked("Decision journal has no genesis record")
        for i, r in enumerate(records, start=1):
            if not isinstance(r, dict) or r.get("format") != JOURNAL_FORMAT:
                raise Blocked("Unknown journal record")
            unsigned = {k: v for k, v in r.items() if k not in ("record_hash", "signature")}
            if (
                r.get("seq") != i
                or r.get("previous") != prev
                or r.get("record_hash") != "sha256:" + sha256_text(canonical(unsigned))
                or not self.registry.verify(
                    r.get("signer", ""), str(r.get("record_hash")).encode("ascii"), r.get("signature", ""), Role.STATE
                )
            ):
                raise Blocked("Decision journal chain or signature mismatch")
            if r.get("chain_id") != self.chain_id:
                raise Blocked("Decision journal chain id mismatch")
            gh = r.get("grant_hash")
            if gh is not None:
                stored = grants.get(gh)
                if stored is None:
                    raise Blocked("Decision references missing grant")
                try:
                    if digest(loads_strict(stored)) != gh:
                        raise Blocked("Stored grant hash mismatch")
                except ValueError as exc:
                    raise Blocked("Stored grant unreadable") from exc
            prev = r["record_hash"]
        for gh, stored in grants.items():
            if not any(r.get("grant_hash") == gh for r in records):
                raise Blocked("Stored grant without decision")
            del stored
        return records


def effect_name(operation_id: str) -> str:
    """File name of the synthetic local effect for an operation id."""
    return hashlib.sha256(operation_id.encode()).hexdigest() + ".txt"
