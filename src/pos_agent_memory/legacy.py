# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Legacy Agent Memory 0.1.0 core: SQLite task memory with a hash-chained event log.

Standard library only. Kept for compatibility with the original 21 legacy tests.
Its claim() uses a plain boolean from a trusted caller; it is NOT an authenticated
authorization and is not used by AgentMemory.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hmac
import json
import os
import secrets
import sqlite3
import sys
from pathlib import Path
from typing import Any

from ._safefile import create_exclusive
from .canonical import ZERO, canonical, digest
from .errors import Blocked

VERSION = "0.1.0"


class LegacyMemory:
    """Task memory: PLAN -> PENDING, CLAIM -> IN_FLIGHT, COMPLETE -> DONE."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise Blocked("Memory missing; never auto-initialize on resume")
        self.db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            if self.db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise Blocked("Unknown schema")
        except BaseException:
            self.db.close()
            raise

    @classmethod
    def initialize(cls, path: str | Path) -> LegacyMemory:
        # Exclusive creation prevents accidental replacement of existing memory.
        if os.path.lexists(path):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(path))
        path = Path(path).resolve()
        fd = create_exclusive(path)
        os.close(fd)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.executescript("""PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL;
                BEGIN IMMEDIATE;
                CREATE TABLE tasks(id TEXT PRIMARY KEY, snapshot TEXT NOT NULL);
                CREATE TABLE events(seq INTEGER PRIMARY KEY, previous TEXT NOT NULL,
                    body TEXT NOT NULL, hash TEXT NOT NULL);
                PRAGMA user_version=1; COMMIT;""")
        return cls(path)

    def close(self) -> None:
        self.db.close()

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self._verify()
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _verify(self) -> dict[str, Any]:
        prev, count, snapshots = ZERO, 0, {}
        for row in self.db.execute("SELECT * FROM events ORDER BY seq"):
            body = json.loads(row["body"])
            count += 1
            if (
                row["seq"] != count
                or row["previous"] != prev
                or not hmac.compare_digest(row["hash"], digest([count, prev, body]))
            ):
                raise Blocked("Evidence chain mismatch")
            ident = body["id"]
            new = body["snapshot"]
            old = snapshots.get(ident)
            if body["event"] == "PLAN":
                valid = old is None and new["state"] == "PENDING" and new["token_hash"] is None
            elif body["event"] == "CLAIM":
                valid = (
                    old is not None
                    and old["state"] == "PENDING"
                    and new["state"] == "IN_FLIGHT"
                    and new == dict(old, state="IN_FLIGHT", token_hash=new["token_hash"])
                    and isinstance(new["token_hash"], str)
                )
            elif body["event"] == "COMPLETE":
                valid = (
                    old is not None
                    and old["state"] == "IN_FLIGHT"
                    and new["state"] == "DONE"
                    and new == dict(old, state="DONE", result=new["result"], checkpoint=new["checkpoint"])
                )
            else:
                valid = False
            if not valid or new["id"] != ident or new["payload_hash"] != digest(new["payload"]):
                raise Blocked("Invalid event transition")
            snapshots[ident] = new
            prev = row["hash"]
        materialized = {r["id"]: json.loads(r["snapshot"]) for r in self.db.execute("SELECT * FROM tasks")}
        if materialized != snapshots:
            raise Blocked("State differs from evidence ledger")
        return {"events": count, "head_sha256": prev, "tasks": len(snapshots)}

    def verify(self) -> dict[str, Any]:
        with self.transaction():
            return self._verify()

    def _get(self, ident: str) -> dict[str, Any]:
        row = self.db.execute("SELECT snapshot FROM tasks WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise Blocked("Unknown action ID")
        return json.loads(row[0])

    def _write(self, event: str, s: dict[str, Any]) -> None:
        last = self.db.execute("SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        n, prev = (last["seq"] + 1, last["hash"]) if last else (1, ZERO)
        body = {"event": event, "id": s["id"], "snapshot": s}
        self.db.execute("INSERT INTO events VALUES(?,?,?,?)", (n, prev, canonical(body), digest([n, prev, body])))
        self.db.execute(
            "INSERT INTO tasks VALUES(?,?) ON CONFLICT(id) DO UPDATE SET snapshot=excluded.snapshot",
            (s["id"], canonical(s)),
        )

    def plan(self, ident: str, payload: Any, checkpoint: str) -> dict[str, Any]:
        if not isinstance(ident, str) or not ident.strip() or len(ident) > 200:
            raise Blocked("Invalid stable action ID")
        ph = digest(payload)
        with self.transaction():
            r = self.db.execute("SELECT snapshot FROM tasks WHERE id=?", (ident,)).fetchone()
            if r:
                s = json.loads(r[0])
                if s["payload_hash"] != ph:
                    raise Blocked("Same ID, different payload")
                return self._public(s)
            s = dict(
                id=ident,
                payload=payload,
                payload_hash=ph,
                state="PENDING",
                checkpoint=checkpoint,
                result=None,
                token_hash=None,
            )
            self._write("PLAN", s)
            return self._public(s)

    def claim(self, ident: str, *, approved: bool = False) -> dict[str, Any]:
        # Demonstration boundary only: trusted caller, not authenticated approval.
        with self.transaction():
            s = self._get(ident)
            if s["state"] != "PENDING":
                return self._public(s)
            if approved is not True:
                return dict(self._public(s), verdict="REJECT", reason="Explicit approval required")
            token = secrets.token_hex(32)
            s.update(state="IN_FLIGHT", token_hash=digest(token))
            self._write("CLAIM", s)
            return dict(self._public(s), verdict="ACT_NOW", token=token, reason="One durable claim issued")

    def complete(self, ident: str, token: str, result: Any, checkpoint: str) -> dict[str, Any]:
        with self.transaction():
            s = self._get(ident)
            if (
                s["state"] != "IN_FLIGHT"
                or not isinstance(token, str)
                or not hmac.compare_digest(s["token_hash"], digest(token))
            ):
                raise Blocked("Invalid completion or replay")
            s.update(state="DONE", result=result, checkpoint=checkpoint)
            self._write("COMPLETE", s)
            return self._public(s)

    @staticmethod
    def _public(s: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in s.items() if k != "token_hash"}
        out["verdict"] = {"PENDING": "WAIT", "IN_FLIGHT": "WAIT", "DONE": "SILENCE"}[s["state"]]
        out["reason"] = {
            "PENDING": "Await explicit claim",
            "IN_FLIGHT": "Outcome uncertain or worker active; no automatic retry",
            "DONE": "Completed; never claim same ID again",
        }[s["state"]]
        return out

    def status(self, ident: str | None = None) -> Any:
        with self.transaction():
            if ident is not None:
                return self._public(self._get(ident))
            return [self._public(json.loads(r[0])) for r in self.db.execute("SELECT snapshot FROM tasks ORDER BY id")]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m pos_agent_memory.legacy", description=__doc__)
    p.add_argument("--db", default="agent_memory.sqlite3")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    sub.add_parser("verify")
    a = sub.add_parser("status")
    a.add_argument("id", nargs="?")
    a = sub.add_parser("plan")
    a.add_argument("id")
    a.add_argument("payload")
    a.add_argument("--checkpoint", default="start")
    a = sub.add_parser("claim")
    a.add_argument("id")
    a.add_argument("--approve", action="store_true")
    a = sub.add_parser("complete")
    a.add_argument("id")
    a.add_argument("token")
    a.add_argument("result")
    a.add_argument("--checkpoint", default="finished")
    args = p.parse_args(argv)
    try:
        opener = LegacyMemory.initialize(args.db) if args.command == "init" else LegacyMemory(args.db)
        with contextlib.closing(opener) as m:
            if args.command in ("init", "verify"):
                out = m.verify()
            elif args.command == "status":
                out = m.status(args.id)
            elif args.command == "plan":
                out = m.plan(args.id, json.loads(args.payload), args.checkpoint)
            elif args.command == "claim":
                out = m.claim(args.id, approved=args.approve)
            else:
                out = m.complete(args.id, args.token, json.loads(args.result), args.checkpoint)
            print(json.dumps(out, ensure_ascii=True, indent=2))
            return 0
    except (Blocked, sqlite3.Error, OSError, ValueError, TypeError, KeyError) as e:
        print(json.dumps({"verdict": "REJECT", "error": str(e)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
