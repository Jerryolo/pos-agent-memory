# Changelog

All notable changes to PoS Agent Memory. LAB releases.

## 0.3.2 - 2026-12-26 - agent-use test fixes

* Opening the memory in a new process with a corrupt or truncated database, an edited state, a missing file, a bad deployment config or a stopped external witness now returns JSON `BLOCKED` with a fixed `reason` code instead of a traceback and exit code 1. New LAB deployment helper `pos_agent_memory.host` with `open_native(deployment)` and `call(deployment, raw_json)`, and CLI commands `init`, `serve-witness`, `grant` and `call`.
* `execute` responses now include `state` and `next_action`, like `status`.
* `INVALID_REQUEST` and `BLOCKED` responses include a short machine-readable `reason` code; `INVALID_REQUEST` also includes `next_action: FIX_REQUEST`. Reason codes are fixed words and never contain paths, keys or stored values.
* `IN_FLIGHT` now gives the same `next_action` (`MANUAL_RECONCILIATION`) in `status` and `inspect`.
* README (EN, with shorter PL and ES sections): new "Connecting an agent" section with deployment setup, witness start, operator grant, request/response examples for status, plan, execute, inspect and search, and the rules that `grant` is a JSON string and `received_at` must equal the grant `issued_at`.
* README and SECURITY.md: the effects directory and the operator key must be inaccessible to the agent process (separate OS user, container or sandbox); `authorises_execution` is always `false` by design and kept for compatibility.
* 33 new regression tests; 174/174 on Linux, Python 3.10-3.13.

## 0.3.1 - 2026-12-26 - round-table audit before publication

* RT-01 fixed: a truncated, empty or corrupt SQLite database raised a raw `sqlite3.DatabaseError`/`OperationalError`. It now fails closed with `Blocked` (open, BEGIN, transaction). Regression tests added.
* RT-02 fixed: `python -m pos_agent_memory --help` printed usage but exited 2; it now exits 0.
* Residual risks documented in README (EN/PL/ES) and SECURITY.md: three-store rollback (and unanchored two-store rollback) can allow the operation to run again if the effect file is deleted; STATE key holder can rewrite state; grant freshness depends on the local clock.
* Supply chain: CI actions pinned to commit SHAs; dependency ranges bounded; workflow `permissions: contents: read`.
* Quickstart now shows creating and activating a virtual environment.

## 0.3.0 - 2026-12-26 - public repository preparation

* Removed the dependency on the private Proof-of-Silence 1.1.2 engine and its pinned loader (`bootstrap.py`, `POS_SOURCE_HASHES.json`, `HGI_POS_PATH`). The engine is not included.
* Added a small `Gate` protocol and a clearly labelled `ReferenceGate` (Ed25519 signed, single-use operator grants) for tests and the demo.
* Added `adapters.decision_from_verdict` for external gates such as the commercial Proof-of-Silence engine or the public PoS Connect client.
* Replaced the engine ledger with a hash-chained, Ed25519-signed decision journal that starts with a genesis record; task-to-decision binding checks are kept.
* Package layout `src/pos_agent_memory`, `pyproject.toml`, runnable demo `python -m pos_agent_memory demo`, examples, CI for Ubuntu and Windows on Python 3.10-3.13, README in English, Polish and Spanish.
* Stored state is now parsed with duplicate-key rejection.
* Witness envelope verification now rejects malformed signatures cleanly instead of raising a raw crypto error.
* All 113 lab tests ported (two engine-loader tests replaced by equivalent no-engine checks); 5 new tests. 118/118 on Linux.

## 0.2.3 - 2026-12-11 - Agent Native LAB

* Added `native.py`: agent-facing facade with `status`, `search`, `inspect` and strict JSON `dispatch`.
* Optional per-transaction `memo` (off by default); performance target 2x not met.
* ASUS lab run: 113/113.

## 0.2.2 - 2026-12-11 - external witness

* Added `anchored.py` and `authority.py`: external monotonic witness with signed compare-and-swap heads.
* Joint rollback of database and local witness: BLOCKED.
* ASUS lab run: 72/72.

## 0.2.1 - 2026-12-11 - PoS integration

* Joined the SQLite agent memory with the PoS gate: signed grants, single-use, crash safety, replay returns SILENCE.
* Open issue at that point: joint rollback of database and local witness.
* ASUS lab run: 57/57.
