# PoS Agent Memory

**An AI agent that remembers where it stopped, asks before it acts, and never repeats a finished operation after a restart.**

PoS Agent Memory is a small Python library that joins a durable operational memory (SQLite, Ed25519-signed state, hash-chained decision journal) with an authorization gate. The agent can plan, crash, restart and be asked again, and the memory answers from what really happened:

| Step | What happens | Answer |
|---|---|---|
| PLAN | operation recorded as pending | `PENDING` / `WAIT`, next: `AWAIT_OPERATOR_GRANT` |
| NO GRANT | execution attempted without a signed operator grant | `REJECT` |
| SIGNED GRANT | grant bound to exactly this operation | `ACT_NOW`, effect done once, state `DONE` |
| RESTART | process closed and memory re-opened from disk | `DONE`, next: `RETURN_STORED_RESULT` |
| RESTART + REPLAY | same request sent again | `SILENCE`, stored result returned, no second effect |
| JOINT LOCAL ROLLBACK | database and local witness restored together | `BLOCKED` by the external witness |

> AI proposes. Humans approve. No Proof, No Action.

*Proof-of-Silence™ Agent Memory, LAB release 0.3.1. Project: [neonai.shop](https://neonai.shop).*

## Quickstart

Requires Python 3.10+ and `cryptography`.

```bash
# from the unpacked ZIP (or a clone), inside the pos-agent-memory folder:
python -m venv .venv
# Linux/macOS: source .venv/bin/activate    Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
python -m pos_agent_memory demo
python -m pytest -q
```

Demo output (Linux, this repository):

```text
PoS Agent Memory demo (LAB) - gate: REFERENCE GATE (test/demo only, not Proof-of-Silence)
INITIAL HEAD: (0, '...')
PLAN: PENDING -> next action AWAIT_OPERATOR_GRANT (verdict WAIT)
STATUS: PENDING / AWAIT_OPERATOR_GRANT
NO GRANT: REJECT (checks: NO_GRANT)
SIGNED OPERATOR GRANT: ACT_NOW -> state DONE
RESULT SHA256 (sha256 of the note bytes): 24ef42ff8d0fc2fea9e3119a021fcc5f17e8aebb220769764e0677f9da2cb945
RESTART: memory closed and re-opened from disk
AFTER RESTART: DONE -> next action RETURN_STORED_RESULT
RESTART + REPLAY: SILENCE (gate not asked again, pos_verdict=None)
INSPECT (read-only): MATCH
LATEST HEAD: (4, '...')
JOINT LOCAL ROLLBACK: BLOCKED (Independent head mismatch; no rollback recovery or action)
EFFECTS: 1
LAB PASS; physical witness host NOT_TESTED; production NO-GO
```

The same story as a script: `python examples/quickstart.py`.

## How it works

```mermaid
stateDiagram-v2
    [*] --> UNKNOWN
    UNKNOWN --> PENDING: plan
    PENDING --> PENDING: no grant or bad grant / REJECT
    PENDING --> PENDING: stale evidence / WAIT
    PENDING --> IN_FLIGHT: gate ACT_NOW, reservation committed before the effect
    IN_FLIGHT --> DONE: effect written and verified
    IN_FLIGHT --> IN_FLIGHT: crash, uncertain effect or replay / WAIT, manual reconciliation
    DONE --> DONE: replay after restart / SILENCE, stored result
    IN_FLIGHT --> BLOCKED: state, signature, journal or witness mismatch
    DONE --> BLOCKED: state, signature, journal or witness mismatch
    BLOCKED --> [*]: human review, no automatic repair
```

1. **Signed state.** The whole memory (tasks, grants, decision journal, revision) is one canonical JSON document in SQLite, signed with Ed25519. Every read and write happens inside a transaction that first verifies the signature, the deployment binding and the journal.
2. **Local witness.** A separate file holds the hash of the latest state. If the database alone is rolled back, the hashes disagree and the memory blocks.
3. **External monotonic witness.** A separate loopback process keeps the latest `(revision, head)` and accepts only compare-and-swap advances, signed in both directions. It is advanced *before* the local commit and *before* any effect, so restoring the database and the local witness together is detected.
4. **Gate decides, memory obeys.** The memory never approves anything. It asks a gate through the small `Gate` interface and acts only on `ACT_NOW`. A reservation (`IN_FLIGHT`) is committed before the effect; the effect is an exclusive-create file, then read back and hashed.
5. **Replay is answered from memory.** A finished operation returns `SILENCE` with its stored result without asking the gate again. An operation left `IN_FLIGHT` returns `WAIT` and is never retried automatically.

### The gate interface

```python
class Gate(Protocol):
    def policy_hash(self) -> str: ...
    def evaluate(self, request, grant_json, *, now, used_grants) -> Decision: ...
    def still_valid(self, decision, *, now) -> bool: ...
    def append_decision(self, journal, request, decision, *, now) -> tuple[str, str]: ...
    def verify_journal(self, journal, grants) -> list[dict]: ...
    def initial_journal(self) -> str: ...
```

* **Reference gate (included).** `ReferenceGate` is a small Ed25519 grant checker for tests and the demo. It is clearly labelled and is **not** Proof-of-Silence. A grant must be signed by a registered operator key, be single-use, and be bound to the exact chain, agent, action and parameters.
* **Proof-of-Silence (not included).** The Proof-of-Silence engine is a private, commercial cryptographic accountability layer sold at [neonai.shop](https://neonai.shop). It is not part of this repository. The public client plugin **PoS Connect** (Apache-2.0) is at [github.com/Jerryolo/pos-connect](https://github.com/Jerryolo/pos-connect) and on PyPI as `pos-connect`. `pos_agent_memory.adapters.decision_from_verdict()` maps an external verdict string to a `Decision` and fails closed on unknown verdicts; a full adapter must also store and verify that gate's journal.

### Agent-facing JSON API

`dispatch(memory, raw_json)` accepts `status`, `inspect`, `search`, `plan` and `execute`. It rejects duplicate keys, unknown fields, `NaN`, and oversized input. `authorises_execution` is always `false`: a response is never a reusable authorization token.

| State | Next action |
|---|---|
| UNKNOWN | PLAN |
| PENDING | AWAIT_OPERATOR_GRANT |
| IN_FLIGHT | MANUAL_RECONCILIATION |
| DONE | RETURN_STORED_RESULT |
| BLOCKED | MANUAL_REVIEW |

## Result SHA256 explained

The lab reports quote `Result SHA256 24ef42ff8d0fc2fea9e3119a021fcc5f17e8aebb220769764e0677f9da2cb945`. In the code, `result` is `sha256(effect_file_bytes)`, and the effect file contains exactly the note text. The demo note is `Synthetic local note`, and:

```bash
printf 'Synthetic local note' | sha256sum
# 24ef42ff8d0fc2fea9e3119a021fcc5f17e8aebb220769764e0677f9da2cb945
```

So the Result SHA256 identifies the *content of the synthetic effect*, not the code, the run or the decision. It is the same in every version and every run that uses the same note, which is expected. The `Record SHA256` is different: it is the hash of the signed decision record for that run and changes with timestamps and request ids. The demo in this repository prints the same Result SHA256.

## Test results

| Run | Environment | Result |
|---|---|---|
| v0.2.1 | Jerzy's ASUS lab run, Windows 11, with the private PoS 1.1.2 engine | 57/57 |
| v0.2.2 | Jerzy's ASUS lab run, Windows 11, with the private PoS 1.1.2 engine | 72/72, joint local rollback BLOCKED |
| v0.2.3 | Jerzy's ASUS lab run, Windows 11, with the private PoS 1.1.2 engine | 113/113 in 54.248 s, EFFECTS 1 |
| v0.2.3 original sources | This Linux box, Python 3.13.5, private engine loaded from the pinned archive, outside this repository | 113/113 in 8.068 s |
| v0.3.1 (this repository) | This Linux box, Python 3.10, 3.11, 3.12 and 3.13, reference gate | 141/141 (118 from 0.3.0 + 23 round-table; 15 of them are the anchor fixture rerun) |

The 113 ported tests keep the original assertions. Two hardening tests that only checked the private engine loader (`test_no_core_fallback`, `test_source_pin_mismatch`) are replaced by equivalent checks that the package imports without any engine and that no engine module is bundled.

## Status & limitations

LAB software. Honest status carried over from the lab reports:

* **PRODUCTION: NO-GO.**
* **PERFORMANCE TARGET 2x: FAIL.** The optional `memo=True` cache gave about 1.07x in the lab benchmark and stays off by default.
* **PHYSICAL WITNESS: NOT_TESTED.** The external witness runs as a separate loopback process on the same host.
* Review status: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet.
* Known residual limit: if the database, the local witness **and** the external witness database are all rolled back together, the rollback is not detected. If the synthetic effect file was also deleted, the same operation can then run again (round-table RED check: ACT_NOW, effect re-created). Without the external witness (plain `AgentMemory`), rolling back the database and the local witness together is enough for the same result.
* Known residual limit: anyone who holds the STATE signing key can rewrite the signed state and journal. The signatures detect edits by someone without that key.
* Known residual limit: grant freshness uses the local clock. A clock moved backwards can make an old grant look fresh again; a clock moved forwards can only cause REJECT or WAIT.
* The only effect is a disposable synthetic local note file. No real payments, external tools or agent integration are included.
* Not covered: remote/TLS witness transport, OS-level enforcement, reconciliation of external side effects, key rotation.
* The signed state stores absolute paths of the witness and effects directory, so a deployment cannot simply be moved.
* Verification re-reads the whole journal on every transaction; cost grows with history.
* No timestamp anchor is included in this repository.

## Repository layout

```text
src/pos_agent_memory/
  memory.py      AgentMemory, AnchoredMemory, NativeMemory
  gate.py        Gate protocol, Decision/Verdict, ReferenceGate (test/demo only)
  adapters.py    verdict mapping for external gates (PoS Connect / commercial PoS)
  witness.py     external monotonic witness (server + client)
  native.py      strict JSON API for a trusted host
  keys.py        Ed25519 signer and key registry
  legacy.py      legacy 0.1 memory core (standard library only)
  demo.py        python -m pos_agent_memory demo
tests/           ported lab tests + new tests
examples/        quickstart.py
```

## License

Apache-2.0, Copyright 2026 Jerzy Skiba. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

Other languages: [Polski](README_PL.md) · [Español](README_ES.md)
