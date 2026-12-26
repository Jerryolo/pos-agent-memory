# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Strict bounded JSON API for a trusted host (agent-native facade). No grant issuance, no reset."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from typing import Any

from .canonical import StrictJSONError, loads_strict
from .errors import Blocked
from .memory import NEXT_ACTION, NativeMemory, describe
from .witness import WitnessError

API = "hgi-agent-native-1"

ALLOWED = {
    "status": {"op", "id"},
    "inspect": {"op", "id"},
    "search": {"op", "prefix", "limit", "after"},
    "plan": {"op", "id", "note", "evidence"},
    "execute": {"op", "id", "note", "evidence", "received_at", "grant"},
}
REQUIRED = {
    "status": {"op", "id"},
    "inspect": {"op", "id"},
    "search": {"op"},
    "plan": {"op", "id", "note", "evidence"},
    "execute": {"op", "id", "note", "evidence", "received_at"},
}

# Fixed reason codes for Blocked errors. Only these codes are ever returned; the
# exception text itself is never copied into a response, so no path, key or
# stored value can leak through "reason".
BLOCK_REASONS = {
    "Missing memory/witness/effect directory; no automatic reset": "DEPLOYMENT_MISSING",
    "Memory database unreadable; no action": "DATABASE_UNREADABLE",
    "Memory database unreadable or corrupt; no action": "DATABASE_CORRUPT",
    "Memory database error; no action": "DATABASE_ERROR",
    "Invalid signed memory": "STATE_SIGNATURE_INVALID",
    "Wrong deployment or policy": "DEPLOYMENT_OR_POLICY_MISMATCH",
    "Rollback or interrupted witness commit; manual recovery required": "LOCAL_WITNESS_MISMATCH",
    "Local witness mismatch": "LOCAL_WITNESS_MISMATCH",
    "Independent head mismatch; no rollback recovery or action": "EXTERNAL_WITNESS_HEAD_MISMATCH",
    "Independent witness unavailable or refused; no action": "EXTERNAL_WITNESS_UNAVAILABLE",
    "Witness chain mismatch": "WITNESS_CHAIN_MISMATCH",
    "Same ID different parameters": "SAME_ID_DIFFERENT_PARAMETERS",
    "Invalid stable operation ID": "INVALID_OPERATION_ID",
    "Invalid note/evidence": "INVALID_NOTE_OR_EVIDENCE",
    "Task identity mismatch": "STATE_INCONSISTENT",
    "Invalid pending task": "STATE_INCONSISTENT",
    "Task/decision binding mismatch": "STATE_INCONSISTENT",
    "Unlinked ACT_NOW record": "STATE_INCONSISTENT",
    "Completion binding failed": "STATE_INCONSISTENT",
    "Unknown task state": "STATE_INCONSISTENT",
    "Nested native transaction": "STATE_INCONSISTENT",
    "Effect post-verification failed": "EFFECT_VERIFICATION_FAILED",
}


class InvalidRequest(ValueError):
    """A request that fails validation, with a fixed machine-readable reason code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def block_reason(exc: BaseException) -> str:
    """Map an opening/verification failure to a fixed reason code (never the message text)."""
    if isinstance(exc, Blocked):
        msg = exc.args[0] if exc.args and isinstance(exc.args[0], str) else ""
        return BLOCK_REASONS.get(msg, "MEMORY_BLOCKED")
    if isinstance(exc, WitnessError):
        return "EXTERNAL_WITNESS_UNAVAILABLE"
    if isinstance(exc, sqlite3.Error):
        return "DATABASE_ERROR"
    if isinstance(exc, OSError):
        return "IO_ERROR"
    if isinstance(exc, UnicodeError):
        return "LOCAL_WITNESS_UNREADABLE"
    return "OPEN_FAILED"


def blocked_response(reason: str) -> str:
    return json.dumps(
        {
            "api": API,
            "ok": False,
            "state": "BLOCKED",
            "next_action": "MANUAL_REVIEW",
            "authorises_execution": False,
            "error": "Blocked",
            "reason": reason,
        }
    )


def invalid_response(reason: str) -> str:
    return json.dumps(
        {
            "api": API,
            "ok": False,
            "state": "INVALID_REQUEST",
            "next_action": "FIX_REQUEST",
            "authorises_execution": False,
            "reason": reason,
        }
    )


def _invalid_reason(exc: BaseException) -> str:
    if isinstance(exc, InvalidRequest):
        return exc.reason
    if isinstance(exc, StrictJSONError):
        return "DUPLICATE_KEY_OR_NONFINITE"
    if isinstance(exc, json.JSONDecodeError):
        return "INVALID_JSON"
    if isinstance(exc, KeyError):
        return "MISSING_FIELD"
    if isinstance(exc, RecursionError):
        return "INVALID_JSON"
    return "INVALID_FIELD_VALUE"


def _validate(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str) or len(raw) > 50000:
        raise InvalidRequest("INVALID_REQUEST_SIZE")
    try:
        q = loads_strict(raw)
    except RecursionError:
        raise InvalidRequest("INVALID_JSON") from None
    except ValueError as exc:
        if isinstance(exc, StrictJSONError):
            raise
        raise InvalidRequest("INVALID_JSON") from None
    if not isinstance(q, dict):
        raise InvalidRequest("NOT_AN_OBJECT")
    op = q.get("op")
    if not isinstance(op, str) or op not in ALLOWED:
        raise InvalidRequest("UNKNOWN_OPERATION")
    if not set(q) <= ALLOWED[op]:
        raise InvalidRequest("UNKNOWN_FIELD")
    if not REQUIRED[op] <= set(q):
        raise InvalidRequest("MISSING_FIELD")
    if op != "search" and (not isinstance(q["id"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", q["id"])):
        raise InvalidRequest("INVALID_OPERATION_ID")
    if op == "execute":
        if not isinstance(q["received_at"], str):
            raise InvalidRequest("INVALID_RECEIVED_AT")
        try:
            t = datetime.fromisoformat(q["received_at"])
        except ValueError:
            raise InvalidRequest("INVALID_RECEIVED_AT") from None
        if t.tzinfo is None:
            raise InvalidRequest("TIMEZONE_REQUIRED")
    return q


def _execute_state(memory: NativeMemory, ident: str, r: dict[str, Any]) -> str:
    if isinstance(r.get("task"), dict) and isinstance(r["task"].get("state"), str):
        return r["task"]["state"]
    if r.get("state") == "DONE":
        return "DONE"
    # REJECT (no/bad grant, same id different parameters) or WAIT after reservation:
    # read the stored state; a verification failure here becomes BLOCKED.
    return memory.status(ident)["state"]


def dispatch(memory: NativeMemory, raw: str) -> str:
    """Handle one JSON request and return a JSON response string.

    authorises_execution is always false: the executor has already handled the
    decision. An API response is not a reusable authorization token.
    """
    try:
        q = _validate(raw)
        op = q["op"]
        out: dict[str, Any]
        if op == "status":
            out = memory.status(q["id"])
        elif op == "inspect":
            out = memory.inspect(q["id"])
        elif op == "search":
            out = memory.search(q.get("prefix", ""), q.get("limit", 25), q.get("after"))
        elif op == "plan":
            r = memory.plan(q["id"], q["note"], q["evidence"])
            out = describe(r["task"])
        else:
            t = datetime.fromisoformat(q["received_at"])
            r = memory.execute(q["id"], q["note"], q["evidence"], t, q.get("grant"))
            state = _execute_state(memory, q["id"], r)
            if state not in NEXT_ACTION:
                raise Blocked("Unknown task state")
            out = {
                "execution_verdict": r["verdict"],
                "pos_verdict": r["verdict"] if "record_hash" in r else None,
                "execution_result": r,
                "state": state,
                "next_action": NEXT_ACTION[state],
                "authorises_execution": False,
            }
        return json.dumps({"api": API, "ok": True, **out}, ensure_ascii=True, allow_nan=False)
    except (Blocked, OSError, sqlite3.Error, WitnessError) as exc:
        return blocked_response(block_reason(exc))
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        return invalid_response(_invalid_reason(exc))
