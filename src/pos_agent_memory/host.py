# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""LAB deployment helper: create a deployment, open it safely, answer JSON requests.

The trusted host owns the deployment directory. The agent process should only be
able to hand JSON requests to the host (for example through `python -m
pos_agent_memory call DEPLOYMENT`) and must not be able to read the operator key,
the STATE key or write the effects directory.

`open_native` and `call` never raise on a failed open: a corrupted state, a
missing file or a witness that is down gives a JSON BLOCKED response with a fixed
`reason` code instead of a traceback.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ._safefile import create_exclusive
from .canonical import loads_strict
from .errors import Blocked
from .gate import ReferenceGate
from .keys import KeyRegistry, Role, Signer
from .memory import AgentMemory, NativeMemory, now, params_for
from .native import blocked_response, dispatch, invalid_response
from .witness import WitnessClient, provision, pub

FORMAT = "pos-agent-memory-deployment-1"
CONFIG = "deployment.json"


def _write_private(path: Path, data: bytes) -> None:
    fd = create_exclusive(path)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _raw(key: Ed25519PrivateKey) -> bytes:
    return key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())


def init_deployment(root: str | Path, chain_id: str = "pos-agent-memory-lab") -> Path:
    """Create a fresh LAB deployment (memory, external witness enrollment, keys). Refuses existing paths."""
    root_exists = os.path.lexists(root)
    root = Path(root).resolve()
    if not isinstance(chain_id, str) or not chain_id or len(chain_id) > 200:
        raise Blocked("Invalid chain id")
    if root_exists or os.path.lexists(root):
        raise Blocked("Refuse reset or existing deployment path")
    root.mkdir(mode=0o700)
    local = root / "agent"
    local.mkdir(mode=0o700)
    remote = root / "authority"
    remote.mkdir(mode=0o700)
    keys = root / "host_keys"
    keys.mkdir(mode=0o700)
    state_key, operator = Signer(), Signer()
    client_key = Ed25519PrivateKey.generate()
    t = now()
    reg = KeyRegistry()
    reg.add_signer(state_key, valid_from=t - timedelta(minutes=1), roles={Role.STATE})
    reg.add_signer(operator, valid_from=t - timedelta(minutes=1), roles={Role.GRANT})
    args = (local / "memory.sqlite3", local / "witness.head", local / "effects", state_key, reg, chain_id)
    with contextlib.closing(AgentMemory.initialize(*args)):
        pass
    _write_private(keys / "state.key", state_key.private_bytes())
    _write_private(keys / "operator.key", operator.private_bytes())
    _write_private(keys / "client.key", _raw(client_key))
    (keys / "registry.json").write_text(json.dumps(reg.to_json_list(), indent=1), encoding="utf-8")
    pin = provision(remote / "head.db", remote / "key", chain_id, pub(client_key), args[1].read_text())
    config = {
        "format": FORMAT,
        "chain_id": chain_id,
        "db": "agent/memory.sqlite3",
        "witness": "agent/witness.head",
        "effects": "agent/effects",
        "state_key": "host_keys/state.key",
        "registry": "host_keys/registry.json",
        "witness_client_key": "host_keys/client.key",
        "witness_pin": pin,
        "witness_port_file": "witness.port",
    }
    (root / CONFIG).write_text(json.dumps(config, indent=1), encoding="utf-8")
    return root / CONFIG


def serve_witness(root: str | Path, port: int = 0) -> int:
    """Run the external witness for a deployment in the foreground and record its port."""
    from .witness import Authority, Handler

    root = Path(root).resolve()
    authority = Authority(root / "authority" / "head.db", root / "authority" / "key")
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.authority = authority
        chosen = str(server.server_address[1])
        (root / "witness.port").write_text(chosen, encoding="utf-8")
        print(chosen, flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
    return 0


def _load(root: Path) -> tuple[tuple[Any, ...], WitnessClient]:
    cfg = loads_strict((root / CONFIG).read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or cfg.get("format") != FORMAT:
        raise Blocked("Deployment config invalid")
    state_key = Signer.from_private_bytes((root / cfg["state_key"]).read_bytes())
    reg = KeyRegistry.from_json_list(loads_strict((root / cfg["registry"]).read_text(encoding="utf-8")))
    client_key = Ed25519PrivateKey.from_private_bytes((root / cfg["witness_client_key"]).read_bytes())
    port = int((root / cfg["witness_port_file"]).read_text(encoding="utf-8").strip())
    client = WitnessClient(port, cfg["chain_id"], client_key, cfg["witness_pin"])
    args = (root / cfg["db"], root / cfg["witness"], root / cfg["effects"], state_key, reg, cfg["chain_id"])
    return args, client


def open_native(deployment: str | Path) -> NativeMemory | str:
    """Open the NativeMemory of a deployment directory.

    Returns the opened memory, or a JSON BLOCKED response string (with a fixed
    `reason`) if it cannot be opened or verified. Never raises for a failed open.
    """
    try:
        args, client = _load(Path(deployment).resolve())
        return NativeMemory(*args, client)
    except Exception:  # noqa: BLE001 - fail closed with JSON, never a traceback to the agent
        return blocked_response(_open_reason(deployment))


def _open_reason(deployment: str | Path) -> str:
    """Re-run the open steps to classify the failure without exposing any message text."""
    from .native import block_reason

    try:
        root = Path(deployment).resolve()
        if not (root / CONFIG).is_file():
            return "DEPLOYMENT_CONFIG_MISSING"
        try:
            args, client = _load(root)
        except Exception:  # noqa: BLE001
            return "DEPLOYMENT_CONFIG_INVALID"
        try:
            m = NativeMemory(*args, client)
        except Exception as exc:  # noqa: BLE001
            return block_reason(exc)
        m.close()
        return "MEMORY_BLOCKED"
    except Exception:  # noqa: BLE001
        return "OPEN_FAILED"


def call(deployment: str | Path, raw: str) -> str:
    """Open the deployment, dispatch one JSON request, close it, and return the JSON response.

    Opening failures return JSON BLOCKED with a reason. The exit behaviour of the
    CLI is 0 whenever a JSON response was produced.
    """
    m = open_native(deployment)
    if isinstance(m, str):
        return m
    try:
        with contextlib.closing(m):
            return dispatch(m, raw)
    except Exception:  # noqa: BLE001
        return blocked_response("MEMORY_BLOCKED")


def issue_operator_grant(
    deployment: str | Path,
    *,
    grant_id: str,
    ident: str,
    note: str,
    evidence: str,
    issued_at: datetime | None = None,
    ttl: timedelta = timedelta(minutes=3),
) -> tuple[str, str]:
    """Operator side: sign a grant for exactly this operation. Returns (grant_json_string, issued_at_iso).

    Must run where the operator key is readable, i.e. not in the agent process.
    """
    root = Path(deployment).resolve()
    cfg = loads_strict((root / CONFIG).read_text(encoding="utf-8"))
    state_key = Signer.from_private_bytes((root / cfg["state_key"]).read_bytes())
    reg = KeyRegistry.from_json_list(loads_strict((root / cfg["registry"]).read_text(encoding="utf-8")))
    operator = Signer.from_private_bytes((root / "host_keys" / "operator.key").read_bytes())
    t = issued_at or now()
    if t.tzinfo is None:
        raise ValueError("Timezone required")
    grant = ReferenceGate(state_key, reg, cfg["chain_id"]).issue_grant(
        operator, grant_id=grant_id, limits=params_for(ident, note, evidence), issued_at=t, expires_at=t + ttl
    )
    return grant, t.isoformat()


def main(argv: list[str]) -> int:
    """python -m pos_agent_memory init|serve-witness|grant|call ..."""
    if not argv:
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "init" and len(rest) in (1, 2):
        try:
            print(init_deployment(rest[0], rest[1] if len(rest) == 2 else "pos-agent-memory-lab"))
            return 0
        except (Blocked, OSError) as exc:
            print(blocked_response("DEPLOYMENT_EXISTS" if "existing" in str(exc) else "DEPLOYMENT_INIT_FAILED"))
            return 0
    if cmd == "serve-witness" and len(rest) == 1:
        try:
            return serve_witness(rest[0])
        except (Blocked, OSError):
            print(blocked_response("WITNESS_START_FAILED"))
            return 1
    if cmd == "call" and len(rest) in (1, 2):
        try:
            raw = Path(rest[1]).read_text(encoding="utf-8") if len(rest) == 2 else sys.stdin.read(50001)
        except (OSError, UnicodeDecodeError):
            print(invalid_response("REQUEST_UNREADABLE"))
            return 0
        print(call(rest[0], raw))
        return 0
    if cmd == "grant" and len(rest) == 6:
        root, gid, ident, note, evidence, issued = rest
        try:
            t = datetime.fromisoformat(issued) if issued != "-" else None
            grant, issued_iso = issue_operator_grant(
                root, grant_id=gid, ident=ident, note=note, evidence=evidence, issued_at=t
            )
        except Exception:  # noqa: BLE001
            print(blocked_response("GRANT_NOT_ISSUED"))
            return 0
        print(json.dumps({"grant": grant, "issued_at": issued_iso}))
        return 0
    print(
        "usage: python -m pos_agent_memory init DIR [CHAIN] | serve-witness DIR | call DIR [REQUEST.json] | "
        "grant DIR GRANT_ID ID NOTE EVIDENCE ISSUED_AT|-",
        file=sys.stderr,
    )
    return 2

