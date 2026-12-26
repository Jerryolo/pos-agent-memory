# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Optional adapters to external authorization gates.

Nothing here imports, bundles or vendors the private Proof-of-Silence engine.
An external gate is connected by implementing the Gate protocol from gate.py.
"""

from __future__ import annotations

from typing import Any

from .gate import Decision, Verdict

VERDICTS = {v.value for v in Verdict}


def decision_from_verdict(verdict: str, checks: list[str] | None = None, **extra: Any) -> Decision:
    """Map a verdict string from an external gate to a Decision. Unknown verdicts fail closed (REJECT)."""
    if verdict not in VERDICTS:
        return Decision(Verdict.REJECT, list(checks or []) + ["UNKNOWN_EXTERNAL_VERDICT"])
    d = Decision(Verdict(verdict), list(checks or []))
    d.grant_hash = extra.get("grant_hash")
    return d


POS_CONNECT_NOTE = (
    "PoS Connect (Apache-2.0, https://github.com/Jerryolo/pos-connect, PyPI: pos-connect) is the public "
    "client plugin for a Proof-of-Silence gate. Its GateClient.decide() returns a Decision whose verdict "
    "can be mapped with decision_from_verdict(). The commercial Proof-of-Silence engine is sold separately "
    "at https://neonai.shop and is not part of this repository. An adapter must also implement journal "
    "storage and verification for the gate it wraps; this mapping helper alone is not a Gate."
)
