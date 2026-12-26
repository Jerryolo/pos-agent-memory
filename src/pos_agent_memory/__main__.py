# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Command line: python -m pos_agent_memory demo | version | init | serve-witness | call | grant."""

from __future__ import annotations

import sys

from . import __version__

USAGE = (
    "usage: python -m pos_agent_memory demo | version | init DIR [CHAIN] | serve-witness DIR | "
    "call DIR [REQUEST.json] | grant DIR GRANT_ID ID NOTE EVIDENCE ISSUED_AT|-"
)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["demo"]:
        from .demo import main as demo_main

        return demo_main()
    if args in (["version"], ["--version"]):
        print(__version__)
        return 0
    if args and args[0] in ("init", "serve-witness", "call", "grant"):
        from .host import main as host_main

        return host_main(args)
    if args in (["-h"], ["--help"], ["help"]):
        print(USAGE)
        return 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
