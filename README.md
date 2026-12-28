# PoS Agent Memory

**LAB release 0.3.5. A Python library that records where an AI agent stopped, waits for a signed operator grant before it acts, and returns the stored result instead of repeating a finished operation after a restart, within the limits in [Status & limitations](#status--limitations).**

PoS Agent Memory is a small Python library that joins a durable operational memory (SQLite, Ed25519-signed state, hash-chained decision journal) with an authorization gate. The host application must call it before an operation runs; it is not a standalone agent and does nothing on its own. It is for developers who build AI agents that perform actions and want those actions to wait for a human operator's signed grant and not run twice after a restart. "Memory" here means the recorded state of operations (where an operation stopped and whether it already ran, i.e. idempotency), not retrieval-augmented generation (RAG), embeddings or vector memory.

The library controls only operations that the application routes through it. It stops nothing by itself; actions performed outside it are not recorded or blocked.

When the application does route an operation through it, the agent can plan, crash, restart and be asked again, and the memory answers from what really happened:

| Step | What happens | Answer |
|---|---|---|
| PLAN | operation recorded as pending | `PENDING` / `WAIT`, next: `AWAIT_OPERATOR_GRANT` |
| NO GRANT | execution attempted without a signed operator grant | `REJECT` |
| SIGNED GRANT | grant bound to exactly this operation | `ACT_NOW`, effect done once, state `DONE` |
| RESTART | process closed and memory re-opened from disk | `DONE`, next: `RETURN_STORED_RESULT` |
| RESTART + REPLAY | same request sent again | `SILENCE`, stored result returned, no second effect |
| JOINT LOCAL ROLLBACK | database and local witness restored together | `BLOCKED` by the external witness |

> AI proposes. Humans approve. No Proof, No Action.

*Proof-of-Silence™ Agent Memory, LAB release 0.3.5. Project: [neonai.shop](https://neonai.shop).*

Comparison of this LAB repository with PoS Standard: [LAB (this repo) vs PoS Standard](#lab-this-repo-vs-pos-standard).

## Quickstart

Requires Python 3.10+ and `cryptography`. The package is not on PyPI; install it from the unpacked ZIP or a clone, as below.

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

## Connecting an agent

Since 0.3.2 a trusted host can create a deployment and answer the agent's JSON requests from the command line, without writing host code. Every call runs in a new process and re-opens the memory from disk, so a restart is the normal case.

### 1. Create the deployment and start the witness (host side)

```bash
python -m pos_agent_memory init ./deploy my-chain-id
python -m pos_agent_memory serve-witness ./deploy      # foreground; prints the port and writes deploy/witness.port
```

`serve-witness` runs in the foreground and keeps running, so it needs a second terminal (or a background service). Leave it running while you send requests from the first terminal; if it is stopped, requests answer `BLOCKED` with `EXTERNAL_WITNESS_UNAVAILABLE`.

`init` creates the signed memory, enrolls the external witness and generates the keys:

```text
deploy/
  deployment.json          paths, chain id, witness pin (public)
  agent/                   memory.sqlite3, witness.head, effects/
  authority/               external witness database and its key
  host_keys/               state.key, operator.key, client.key, registry.json
```

`init` refuses an existing directory; nothing is ever reset automatically.

### 2. Send requests (agent side)

```bash
echo '{"op":"status","id":"order-0001"}' | python -m pos_agent_memory call ./deploy
python -m pos_agent_memory call ./deploy request.json
```

From Python, `pos_agent_memory.call(deployment, raw_json)` does the same. `open_native(deployment)` returns an opened `NativeMemory`, or a JSON BLOCKED response string if the memory cannot be opened or verified. If you build `NativeMemory` yourself, opening it verifies the state and contacts the external witness, so catch failures there too; `call` and `open_native` already do.

The CLI prints one JSON response and exits 0 whenever a response was produced, including `BLOCKED` and `INVALID_REQUEST`. Read the JSON, not the exit code.

### 3. Operator grant (human side)

```bash
python -m pos_agent_memory grant ./deploy grant-0001 order-0001 "Synthetic local note" "Owner approved exact synthetic note" -
```

prints `{"grant": "...", "issued_at": "..."}`. The last argument is the issue time in ISO format with a time zone, or `-` for now. The grant is valid for 3 minutes. This command reads `host_keys/operator.key`, so it runs on the operator side, never in the agent process.

### Request and response examples

Two names in the responses come from the project's history. `pos_verdict` is the verdict returned by whichever gate is connected; in this repository and in the demo that is the included `ReferenceGate` (test/demo only, not Proof-of-Silence). Proof-of-Silence is an optional external gate that is not included here and would be connected through the `Gate` interface. `hgi-agent-native-1` is the name of the JSON API format, kept unchanged so existing clients keep working.

Hashes and record hashes differ between runs; states and next actions do not. Each example is one request and the response it produced in this repository.

Status of an unknown operation:

```json
{"op": "status", "id": "order-0001"}
{"api": "hgi-agent-native-1", "ok": true, "state": "UNKNOWN", "next_action": "PLAN", "authorises_execution": false, "task": null, "pos_verdict": null}
```

Plan:

```json
{"op": "plan", "id": "order-0001", "note": "Synthetic local note", "evidence": "Owner approved exact synthetic note"}
{"api": "hgi-agent-native-1", "ok": true, "state": "PENDING", "next_action": "AWAIT_OPERATOR_GRANT", "authorises_execution": false, "task": {"state": "PENDING", "...": "..."}, "pos_verdict": null}
```

Execute without a grant:

```json
{"op": "execute", "id": "order-0001", "note": "Synthetic local note", "evidence": "Owner approved exact synthetic note", "received_at": "2026-12-26T13:00:00+00:00"}
{"api": "hgi-agent-native-1", "ok": true, "execution_verdict": "REJECT", "pos_verdict": "REJECT", "execution_result": {"verdict": "REJECT", "checks": ["NO_GRANT"], "record_hash": "sha256:..."}, "state": "PENDING", "next_action": "AWAIT_OPERATOR_GRANT", "authorises_execution": false}
```

Execute with the operator grant (`received_at` copied from the grant's `issued_at`):

```json
{"op": "execute", "id": "order-0001", "note": "Synthetic local note", "evidence": "Owner approved exact synthetic note", "received_at": "2026-12-26T13:40:43+00:00", "grant": "{\"action\":\"record_note\",\"chain_id\":\"doc-chain\", ... ,\"signature\":\"ed25519:...\"}"}
{"api": "hgi-agent-native-1", "ok": true, "execution_verdict": "ACT_NOW", "pos_verdict": "ACT_NOW", "execution_result": {"verdict": "ACT_NOW", "state": "DONE", "record_hash": "sha256:...", "result": "24ef42ff8d0fc2fea9e3119a021fcc5f17e8aebb220769764e0677f9da2cb945"}, "state": "DONE", "next_action": "RETURN_STORED_RESULT", "authorises_execution": false}
```

The same request again, after a restart (new process):

```json
{"api": "hgi-agent-native-1", "ok": true, "execution_verdict": "SILENCE", "pos_verdict": null, "execution_result": {"verdict": "SILENCE", "task": {"state": "DONE", "...": "..."}}, "state": "DONE", "next_action": "RETURN_STORED_RESULT", "authorises_execution": false}
```

Inspect (read-only observation of the effect file):

```json
{"op": "inspect", "id": "order-0001"}
{"api": "hgi-agent-native-1", "ok": true, "state": "DONE", "next_action": "RETURN_STORED_RESULT", "...": "...", "observation": "MATCH", "automatic_recovery": false}
```

Search:

```json
{"op": "search", "prefix": "order-", "limit": 10}
{"api": "hgi-agent-native-1", "ok": true, "items": [{"operation_id": "order-0001", "state": "DONE", "next_action": "RETURN_STORED_RESULT", "...": "..."}], "next_cursor": null, "revision": 4, "authorises_execution": false}
```

Invalid request and blocked memory:

```json
{"op": "status", "id": "abc"}
{"api": "hgi-agent-native-1", "ok": false, "state": "INVALID_REQUEST", "next_action": "FIX_REQUEST", "authorises_execution": false, "reason": "INVALID_OPERATION_ID"}

{"api": "hgi-agent-native-1", "ok": false, "state": "BLOCKED", "next_action": "MANUAL_REVIEW", "authorises_execution": false, "error": "Blocked", "reason": "EXTERNAL_WITNESS_UNAVAILABLE"}
```

### Rules the agent must follow

* **`grant` must be a JSON **string**** containing the grant JSON, exactly as the `grant` command returned it. A grant sent as a JSON object is a valid request but the gate answers `REJECT` with `INVALID_GRANT_FORMAT`.
* **`received_at` must equal the grant's `issued_at`** (same instant) for the reference gate, and must carry a time zone. Do not put the current time there: a valid grant with a different `received_at` is `REJECT` with `EVIDENCE_TIME_MISMATCH`. Without a grant, any time with a zone is accepted and the answer is `REJECT` / `NO_GRANT`.
* Operation ids match `[A-Za-z0-9_-]{8,100}`. Unknown fields, duplicate keys and `NaN` are rejected.
* Since 0.3.2 every `execute` response carries `state` and `next_action`, like `status`. `INVALID_REQUEST` and `BLOCKED` carry a short `reason` code (for example `INVALID_OPERATION_ID`, `TIMEZONE_REQUIRED`, `DATABASE_CORRUPT`, `STATE_SIGNATURE_INVALID`, `LOCAL_WITNESS_MISMATCH`, `EXTERNAL_WITNESS_UNAVAILABLE`). Reason codes are fixed words; they never contain paths, keys or stored values.
* For `IN_FLIGHT`, `status` and `inspect` both answer `next_action: MANUAL_RECONCILIATION`.
* `authorises_execution` is always `false` by design. A response describes what already happened; it is not a permission slip that the agent could keep and present later to execute something. Execution happens only inside the executor, after the gate decided `ACT_NOW` for that exact request. The field is kept so existing clients that check it keep working.

### Isolation

The effects directory and the operator key must be inaccessible to the agent process. Run the agent under a separate OS user, container or sandbox that can only pass JSON requests to the host (for example through `call`), and keep `deploy/agent/effects`, `deploy/host_keys` and `deploy/authority` readable and writable only by the host and operator accounts. Otherwise the agent can write an effect file directly, bypassing the gate, or read the operator key and sign its own grant. The library cannot enforce this; it is a deployment requirement. The same applies to the STATE key, whose holder can rewrite the signed state.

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
| v0.2.1 | Author's Windows 11 lab run (ASUS laptop), with the private PoS 1.1.2 engine | 57/57 |
| v0.2.2 | Author's Windows 11 lab run (ASUS laptop), with the private PoS 1.1.2 engine | 72/72, joint local rollback BLOCKED |
| v0.2.3 | Author's Windows 11 lab run (ASUS laptop), with the private PoS 1.1.2 engine | 113/113 in 54.248 s, EFFECTS 1 |
| v0.2.3 original sources | Linux, Python 3.13.5, private engine loaded from the pinned archive, outside this repository | 113/113 in 8.068 s |
| v0.3.5 (this repository) | Linux, Python 3.10, 3.11, 3.12 and 3.13, reference gate | 196/196 (186 from 0.3.4 + 10 symlink tests) |
| v0.3.4 | Linux, Python 3.10, 3.11, 3.12 and 3.13, reference gate | 186/186 (182 from 0.3.3 + 4 documentation tests) |
| v0.3.3 | Linux, Python 3.10, 3.11, 3.12 and 3.13, reference gate | 182/182 (174 from 0.3.2 + 8 new) |
| v0.3.2 | Linux, Python 3.10, 3.11, 3.12 and 3.13, reference gate | 174/174 (141 from 0.3.1 + 33 agent-use fixes) |
| v0.3.1 | Linux, Python 3.10, 3.11, 3.12 and 3.13, reference gate | 141/141 (118 from 0.3.0 + 23 internal pre-publication review; 15 of them are the anchor fixture rerun) |

The 113 ported tests keep the original assertions. Two hardening tests that only checked the private engine loader (`test_no_core_fallback`, `test_source_pin_mismatch`) are replaced by equivalent checks that the package imports without any engine and that no engine module is bundled.

## Status & limitations

LAB software. Honest status carried over from the lab reports:

* **PRODUCTION: NO-GO.**
* **PERFORMANCE TARGET 2x: FAIL.** The optional `memo=True` cache gave about 1.07x in the lab benchmark and stays off by default.
* **PHYSICAL WITNESS: NOT_TESTED.** The external witness runs as a separate loopback process on the same host.
* Review status: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet.
* Known residual limit: if the database, the local witness **and** the external witness database are all rolled back together, the rollback is not detected. If the synthetic effect file was also deleted, the same operation can then run again (internal pre-publication RED check: ACT_NOW, effect re-created). Without the external witness (plain `AgentMemory`), rolling back the database and the local witness together is enough for the same result.
* Known residual limit: anyone who holds the STATE signing key can rewrite the signed state and journal. The signatures detect edits by someone without that key.
* Known residual limit: grant freshness uses the local clock. A clock moved backwards can make an old grant look fresh again; a clock moved forwards can only cause REJECT or WAIT.
* The library controls only operations that the application routes through it. It stops nothing by itself; actions performed outside it are not recorded or blocked.
* Personal data: the library has no command to delete a single operation. Notes and evidence are stored in plain text in the signed state, the operation id is also written into the hash-chained, signed decision journal, and the note text is written to the effect file, and a used operator grant is stored with its limits, which contain the same note and evidence. Removing one entry by hand would break the signatures and hash chain, and the memory would block. Do not store personal data in notes, evidence or identifiers; use synthetic or pseudonymous identifiers. If you nevertheless store personal data there, you (the operator) are the data controller and are responsible for the lawful basis, retention and deletion under GDPR.
* Stored content is not checked: the library records what it is given and does not judge whether a stored note or evidence is true or safe. Treat stored content as untrusted input (memory poisoning, prompt injection through stored text).
* Not intended for safety-critical use without independent review.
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
  host.py        LAB deployment helper: init, serve-witness, grant, call
  keys.py        Ed25519 signer and key registry
  legacy.py      legacy 0.1 memory core (standard library only)
  demo.py        python -m pos_agent_memory demo
tests/           ported lab tests + new tests
examples/        quickstart.py
```

## LAB (this repo) vs PoS Standard

| | LAB (this repo) | PoS Standard |
|---|---|---|
| Licence | Apache-2.0 | Commercial licence: use in your own organisation, including production; no redistribution. The LICENSE file in the download is the binding text. |
| Gate | Included `ReferenceGate`, for tests and the demo only; not Proof-of-Silence | Proof-of-Silence v1.1.3: downloadable Python action gate and offline verifier |
| Support | None; provided "AS IS", without warranties | Per the store terms |
| Status | LAB; production NO-GO | As described on the store page: for your own AI agents and internal systems, including production use in your organisation |

Production version: PoS Standard €49 at https://neonai.shop

## License

Apache-2.0, Copyright 2026 Jerzy Skiba. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

Provided under Apache-2.0 on an "AS IS" basis, without warranties; see LICENSE.

Other languages: [Polski](README_PL.md) · [Español](README_ES.md)
