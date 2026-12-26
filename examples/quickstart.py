# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Quickstart: the same story as the demo command, as a plain script."""

from pos_agent_memory.demo import run_demo

if __name__ == "__main__":
    summary = run_demo()
    raise SystemExit(0 if summary["effects"] == 1 and summary["replay"] == "SILENCE" else 1)
