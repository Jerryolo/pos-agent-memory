# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Ed25519 signers and a small public-key registry used by the memory and the reference gate.

These keys protect the memory state and the reference gate records. They are
generated at runtime for the lab; no key material ships with this package.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .canonical import canonical, digest


class Role(str, Enum):
    """Roles a registered key may hold."""

    STATE = "STATE"  # signs the memory state and the decision journal
    GRANT = "GRANT"  # a human operator key that may sign grants


def _raw_public(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


class Signer:
    """An Ed25519 private key with a short key id (first 16 hex chars of SHA-256 of the public key)."""

    def __init__(self, key: Ed25519PrivateKey | None = None) -> None:
        self._key = key or Ed25519PrivateKey.generate()
        self.public_hex = _raw_public(self._key.public_key()).hex()
        self.key_id = digest(self.public_hex)[:16]

    @classmethod
    def from_private_bytes(cls, data: bytes) -> Signer:
        return cls(Ed25519PrivateKey.from_private_bytes(data))

    def private_bytes(self) -> bytes:
        """Raw private bytes, only for handing a lab key to a spawned test worker."""
        return self._key.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        )

    def sign(self, data: bytes) -> str:
        return "ed25519:" + self._key.sign(data).hex()


@dataclass(frozen=True)
class KeyEntry:
    key_id: str
    public_hex: str
    roles: tuple[str, ...]
    valid_from: str
    note: str = ""


class KeyRegistry:
    """Public keys with roles. fingerprint() binds a deployment to its registry."""

    def __init__(self) -> None:
        self.entries: dict[str, KeyEntry] = {}

    def add_signer(self, signer: Signer, *, valid_from: datetime, roles: set[Role], note: str = "") -> None:
        self.entries[signer.key_id] = KeyEntry(
            signer.key_id, signer.public_hex, tuple(sorted(r.value for r in roles)), valid_from.isoformat(), note
        )

    def has_role(self, key_id: str, role: Role, at: datetime | None = None) -> bool:
        entry = self.entries.get(key_id)
        if entry is None or role.value not in entry.roles:
            return False
        if at is not None and at < datetime.fromisoformat(entry.valid_from):
            return False
        return True

    def verify(self, key_id: str, data: bytes, signature: str, role: Role | None = None) -> bool:
        entry = self.entries.get(key_id)
        if entry is None or not isinstance(signature, str) or not signature.startswith("ed25519:"):
            return False
        if role is not None and role.value not in entry.roles:
            return False
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(entry.public_hex)).verify(
                bytes.fromhex(signature[len("ed25519:") :]), data
            )
            return True
        except (InvalidSignature, ValueError):
            return False

    def fingerprint(self) -> str:
        return digest(self.to_json_list())

    def to_json_list(self) -> list[dict[str, Any]]:
        return [
            {
                "key_id": e.key_id,
                "public_hex": e.public_hex,
                "roles": list(e.roles),
                "valid_from": e.valid_from,
                "note": e.note,
            }
            for e in sorted(self.entries.values(), key=lambda e: e.key_id)
        ]

    @classmethod
    def from_json_list(cls, items: list[dict[str, Any]]) -> KeyRegistry:
        reg = cls()
        for item in items:
            reg.entries[item["key_id"]] = KeyEntry(
                item["key_id"], item["public_hex"], tuple(item["roles"]), item["valid_from"], item.get("note", "")
            )
        return reg

    def metadata(self) -> str:
        """Canonical text of all registry metadata (used by the optional memo key)."""
        return canonical([self.to_json_list(), sorted(self.entries)])
