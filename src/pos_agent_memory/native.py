"""Strict bounded JSON API for a trusted host (agent-native facade). No grant issuance, no reset."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from typing import Any

from .canonical import loads_strict
from .errors import Blocked
from .memory import NativeMemory, describe

API = "hgi-agent-native-1"

ALLOWED = {
    "status": {"op", "id"},
    "inspect": {"op", "id"},
    "search": {"op", "prefix", "limit", "after"},
    "plan": {"op", "id", "note", "evidence"},
    "execute": {"op", "id", "note", "evidence", "received_at", "grant"},
}


def dispatch(memory: NativeMemory, raw: str) -> str:
    """Handle one JSON request and return a JSON response string.

    authorises_execution is always false: the executor has already handled the
    decision. An API response is not a reusable authorization token.
    """
    try:
        if not isinstance(raw, str) or len(raw) > 50000:
            raise ValueError("Invalid request size")
        q = loads_strict(raw)
        if not isinstance(q, dict):
            raise ValueError("Object required")
        op = q.get("op")
        if not isinstance(op, str) or op not in ALLOWED or not set(q) <= ALLOWED[op]:
            raise ValueError("Unknown operation or field")
        if op != "search" and (not isinstance(q.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", q["id"])):
            raise ValueError("Invalid operation id")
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
            if t.tzinfo is None:
                raise ValueError("Timezone required")
            r = memory.execute(q["id"], q["note"], q["evidence"], t, q.get("grant"))
            out = {
                "execution_verdict": r["verdict"],
                "pos_verdict": r["verdict"] if "record_hash" in r else None,
                "execution_result": r,
                "authorises_execution": False,
            }
        return json.dumps({"api": API, "ok": True, **out}, ensure_ascii=True, allow_nan=False)
    except (Blocked, OSError, sqlite3.Error) as exc:
        return json.dumps(
            {
                "api": API,
                "ok": False,
                "state": "BLOCKED",
                "next_action": "MANUAL_REVIEW",
                "authorises_execution": False,
                "error": type(exc).__name__,
            }
        )
    except (ValueError, TypeError, KeyError, RecursionError):
        return json.dumps({"api": API, "ok": False, "state": "INVALID_REQUEST", "authorises_execution": False})
