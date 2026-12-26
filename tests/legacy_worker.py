# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Subprocess worker for the legacy memory crash/replay tests (synthetic append effect)."""

import contextlib
import json
import os
import sys

from pos_agent_memory.legacy import LegacyMemory


def worker(db, effects, ident, crash):
    with contextlib.closing(LegacyMemory(db)) as m:
        claim = m.claim(ident, approved=True)
        if claim["verdict"] != "ACT_NOW":
            print(json.dumps(claim))
            return
        if crash == "before":
            os._exit(70)
        with open(effects, "a", encoding="utf-8") as f:
            f.write(ident + "\n")
            f.flush()
            os.fsync(f.fileno())
        if crash == "after":
            os._exit(71)
        print(json.dumps(m.complete(ident, claim["token"], {"synthetic_effect": "appended"}, "step-completed")))


if __name__ == "__main__":
    worker(*sys.argv[1:])
