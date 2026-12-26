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
