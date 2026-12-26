"""Command line: python -m pos_agent_memory demo | version."""

from __future__ import annotations

import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["demo"]:
        from .demo import main as demo_main

        return demo_main()
    if args in (["version"], ["--version"]):
        print(__version__)
        return 0
    if args in (["-h"], ["--help"], ["help"]):
        print("usage: python -m pos_agent_memory demo | version")
        return 0
    print("usage: python -m pos_agent_memory demo | version", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
