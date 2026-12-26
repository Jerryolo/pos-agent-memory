# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""LAB monotonic witness: remembers the latest (revision, head) of one memory chain.

Loopback transport only. Ed25519 signatures authenticate both directions; they do
not provide confidentiality. A real deployment needs the witness in a separate
trust domain (another host or device). No automatic provisioning or recovery.

Run it:  python -m pos_agent_memory.witness serve HEAD.db KEY --port 0
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import re
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

PROTOCOL = "HGI-WITNESS-1"


class WitnessError(RuntimeError):
    """The witness is unavailable, refused the request, or answered inconsistently."""


def enc(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def strict(raw: bytes) -> Any:
    def pairs(xs: list[tuple[str, Any]]) -> dict[str, Any]:
        d: dict[str, Any] = {}
        for k, v in xs:
            if k in d:
                raise WitnessError("Duplicate field")
            d[k] = v
        return d

    def bad(x: str) -> Any:
        raise WitnessError("Nonfinite constant")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=bad)


def pub(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def valid_head(h: Any) -> bool:
    return isinstance(h, str) and re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", h) is not None


def valid_rev(n: Any) -> bool:
    return type(n) is int and 0 <= n < 2**63 - 1


def sign(key: Ed25519PrivateKey, b: dict[str, Any]) -> dict[str, Any]:
    return {"body": b, "signature": key.sign(enc(b)).hex()}


def verify(key: Ed25519PublicKey, e: Any) -> dict[str, Any]:
    if (
        not isinstance(e, dict)
        or set(e) != {"body", "signature"}
        or not isinstance(e["body"], dict)
        or not isinstance(e["signature"], str)
    ):
        raise WitnessError("Envelope invalid")
    try:
        key.verify(bytes.fromhex(e["signature"]), enc(e["body"]))
    except (InvalidSignature, ValueError) as exc:
        raise WitnessError("Envelope signature invalid") from exc
    return e["body"]


def private_bytes(k: Ed25519PrivateKey) -> bytes:
    return k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())


def open_db(path: str | Path) -> sqlite3.Connection:
    c = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5)
    c.execute("PRAGMA synchronous=FULL")
    return c


def provision(db: str | Path, keyfile: str | Path, chain: str, client_public: str, head: str) -> str:
    """Explicit offline enrollment of a fresh deployment only (revision 0). Returns the witness public key."""
    db, keyfile = Path(db), Path(keyfile)
    if not valid_head(head) or not isinstance(chain, str) or not chain or len(chain) > 200:
        raise WitnessError("Bad enrollment")
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(client_public))
    if db.exists() or keyfile.exists():
        raise WitnessError("Enrollment exists: no reset")
    k = Ed25519PrivateKey.generate()
    # Exclusive creation; partial provisioning blocks, never overwrites.
    fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(private_bytes(k))
        f.flush()
        os.fsync(f.fileno())
    fd = os.open(db, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    with contextlib.closing(open_db(db)) as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            "CREATE TABLE head (id INTEGER PRIMARY KEY CHECK(id=1), chain TEXT, client TEXT, "
            "authority TEXT, rev INTEGER, digest TEXT)"
        )
        c.execute("INSERT INTO head VALUES(1,?,?,?,?,?)", (chain, client_public, pub(k), 0, head))
        c.execute("COMMIT")
    return pub(k)


class Authority:
    """Server side of the witness: stores one monotonic head and accepts compare-and-swap advances."""

    def __init__(self, db: str | Path, keyfile: str | Path) -> None:
        self.db = Path(db)
        self.key = Ed25519PrivateKey.from_private_bytes(Path(keyfile).read_bytes())
        with contextlib.closing(open_db(db)) as c:
            row = c.execute("SELECT chain,client,authority,rev,digest FROM head WHERE id=1").fetchone()
            if row is None or row[2] != pub(self.key) or not valid_rev(row[3]) or not valid_head(row[4]):
                raise WitnessError("Witness config mismatch")
            self.chain, self.client = row[:2]
        self.client_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(self.client))

    def handle(self, envelope: Any) -> dict[str, Any]:
        b = verify(self.client_key, envelope)
        fields = {"protocol", "chain", "nonce", "op", "old_rev", "old_head", "new_rev", "new_head"}
        if (
            set(b) != fields
            or b["protocol"] != PROTOCOL
            or b["chain"] != self.chain
            or not isinstance(b["nonce"], str)
            or not re.fullmatch("[0-9a-f]{64}", b["nonce"])
        ):
            raise WitnessError("Request scope")
        op = b["op"]
        if op == "read":
            if any(b[k] is not None for k in ("old_rev", "old_head", "new_rev", "new_head")):
                raise WitnessError("Read fields")
        elif op == "advance":
            if (
                not valid_rev(b["old_rev"])
                or not valid_rev(b["new_rev"])
                or b["new_rev"] != b["old_rev"] + 1
                or not valid_head(b["old_head"])
                or not valid_head(b["new_head"])
                or b["old_head"] == b["new_head"]
            ):
                raise WitnessError("Advance fields")
        else:
            raise WitnessError("Unknown operation")
        with contextlib.closing(open_db(self.db)) as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT chain,client,authority,rev,digest FROM head WHERE id=1").fetchone()
            if (
                row is None
                or tuple(row[:3]) != (self.chain, self.client, pub(self.key))
                or not valid_rev(row[3])
                or not valid_head(row[4])
            ):
                raise WitnessError("Authority state invalid")
            rev, head = row[3:]
            ok = True
            if op == "advance":
                ok = (rev, head) == (b["old_rev"], b["old_head"])
                if ok:
                    rev, head = b["new_rev"], b["new_head"]
                    c.execute("UPDATE head SET rev=?,digest=? WHERE id=1", (rev, head))
            c.execute("COMMIT")
        return sign(
            self.key,
            {
                "protocol": PROTOCOL,
                "chain": self.chain,
                "nonce": b["nonce"],
                "request_hash": hashlib.sha256(enc(b)).hexdigest(),
                "ok": ok,
                "rev": rev,
                "head": head,
            },
        )


class Handler(BaseHTTPRequestHandler):
    server: Any

    def log_message(self, *a: Any) -> None:
        pass

    def do_POST(self) -> None:
        try:
            if self.path != "/witness":
                raise WitnessError("Unknown endpoint")
            self.connection.settimeout(4)
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 16384:
                raise WitnessError("Request length")
            data = enc(self.server.authority.handle(strict(self.rfile.read(n))))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            self.send_error(400, "Witness refused")


def serve(db: str | Path, keyfile: str | Path, port: int) -> None:
    a = Authority(db, keyfile)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.authority = a  # type: ignore[attr-defined]
        print(server.server_address[1], flush=True)
        server.serve_forever()


class WitnessClient:
    """Client side: signed read and compare-and-swap advance against a loopback witness."""

    def __init__(self, port: int, chain: str, signer: Ed25519PrivateKey, authority_public: str) -> None:
        if type(port) is not int or not 1 <= port <= 65535:
            raise WitnessError("Port invalid")
        self.port, self.chain, self.signer = port, chain, signer
        self.authority = Ed25519PublicKey.from_public_bytes(bytes.fromhex(authority_public))

    def exchange(self, envelope: dict[str, Any]) -> Any:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            c.request("POST", "/witness", body=enc(envelope), headers={"Content-Type": "application/json"})
            r = c.getresponse()
            data = r.read(16385)
            if r.status != 200 or len(data) > 16384:
                raise WitnessError("Witness unavailable/refused")
            return strict(data)
        finally:
            c.close()

    def call(
        self,
        op: str,
        old_rev: int | None = None,
        old_head: str | None = None,
        new_rev: int | None = None,
        new_head: str | None = None,
    ) -> tuple[int, str]:
        b = dict(
            protocol=PROTOCOL,
            chain=self.chain,
            nonce=secrets.token_hex(32),
            op=op,
            old_rev=old_rev,
            old_head=old_head,
            new_rev=new_rev,
            new_head=new_head,
        )
        try:
            r = verify(self.authority, self.exchange(sign(self.signer, b)))
            if (
                set(r) != {"protocol", "chain", "nonce", "request_hash", "ok", "rev", "head"}
                or r["protocol"] != b["protocol"]
                or r["chain"] != self.chain
                or r["nonce"] != b["nonce"]
                or r["request_hash"] != hashlib.sha256(enc(b)).hexdigest()
                or r["ok"] is not True
                or not valid_rev(r["rev"])
                or not valid_head(r["head"])
            ):
                raise WitnessError("Response invalid or CAS conflict")
            if op == "advance" and (r["rev"], r["head"]) != (new_rev, new_head):
                raise WitnessError("Advance response mismatch")
            return r["rev"], r["head"]
        except Exception as e:
            raise WitnessError("Independent witness check failed") from e

    def read(self) -> tuple[int, str]:
        return self.call("read")

    def advance(self, old_rev: int, old_head: str, new_rev: int, new_head: str) -> tuple[int, str]:
        return self.call("advance", old_rev, old_head, new_rev, new_head)


# Backwards-compatible name from the lab sources.
Client = WitnessClient


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m pos_agent_memory.witness", description=__doc__)
    sub = p.add_subparsers(dest="op", required=True)
    i = sub.add_parser("init")
    i.add_argument("db")
    i.add_argument("key")
    i.add_argument("chain")
    i.add_argument("client_public")
    i.add_argument("head")
    s = sub.add_parser("serve")
    s.add_argument("db")
    s.add_argument("key")
    s.add_argument("--port", type=int, default=8765)
    a = p.parse_args(argv)
    if a.op == "init":
        print(provision(a.db, a.key, a.chain, a.client_public, a.head))
    else:
        serve(a.db, a.key, a.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
