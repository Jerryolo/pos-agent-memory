# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Canonical JSON helpers and a strict JSON parser (duplicate keys and NaN rejected)."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Any

ZERO = "0" * 64


class StrictJSONError(ValueError):
    """Raised for duplicate object keys or non-finite numbers."""


def canonical(value: Any) -> str:
    """Return deterministic JSON: sorted keys, no insignificant whitespace, UTF-8 text."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    """SHA-256 hex digest of the canonical JSON form."""
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def loads_strict(raw: str | bytes) -> Any:
    """Parse JSON, rejecting duplicate keys and NaN/Infinity constants."""

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, val in items:
            if key in out:
                raise StrictJSONError("Duplicate field")
            out[key] = val
        return out

    def bad(name: str) -> Any:
        raise StrictJSONError("Non-finite constant: " + name)

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=bad)


def is_nfc(text: str) -> bool:
    return unicodedata.normalize("NFC", text) == text
