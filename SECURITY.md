# Security

PoS Agent Memory is LAB software. Production status: NO-GO.

Review status: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet.

## Reporting a problem

Please report suspected vulnerabilities privately to the maintainer through [neonai.shop](https://neonai.shop) rather than in a public issue. Include the version, steps to reproduce with synthetic data, and the observed output. Do not include keys, tokens or personal data.

## Known limits

* Rolling back the database, the local witness and the external witness database together is not detected. If the synthetic effect file is also deleted, the operation can run again.
* Without the external witness (plain `AgentMemory`), rolling back the database and the local witness together is not detected.
* A holder of the STATE signing key can rewrite the signed state and journal; signatures detect edits made without that key.
* Grant freshness depends on the local clock; moving the clock backwards can make an old grant look fresh.
* A truncated or corrupt database fails closed with `Blocked` (since 0.3.1).
* The external witness runs on loopback on the same host; physical separation is not tested.
* The reference gate is for tests and the demo only. It is not Proof-of-Silence.
* No automatic recovery: uncertain effects stay `IN_FLIGHT` for human review.
* The library controls only operations that the application routes through it. It stops nothing by itself; actions performed outside it are not recorded or blocked.
* Stored content is not checked: the library records what it is given and does not judge whether a stored note or evidence is true or safe. Treat stored content as untrusted input (memory poisoning, prompt injection through stored text), and do not let an agent act on stored text without its own checks.
* No single-entry deletion: there is no command to delete one operation. Notes and evidence are stored in plain text in the signed state and in stored grants, the operation id is written into the hash-chained, signed decision journal, and the note is written to the effect file. Do not store personal data there.
* Not intended for safety-critical use without independent review.
* Since 0.3.2, opening the memory in a new process through `call` or `open_native` returns JSON `BLOCKED` with a fixed `reason` code instead of a traceback. The reason codes never contain paths, keys or stored values.

## Deployment isolation

The effects directory and the operator key must be inaccessible to the agent process. Run the agent under a separate OS user, container or sandbox that can only pass JSON requests to the trusted host, and keep the effects directory, `host_keys` and the witness authority readable and writable only by the host and operator accounts. The library does not enforce operating-system permissions. If the agent can write the effects directory, it can create an effect file without passing the gate; if it can read the operator key, it can sign its own grant and receive `ACT_NOW`. The STATE key must be protected the same way, because its holder can rewrite the signed state.
