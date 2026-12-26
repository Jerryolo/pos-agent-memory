# Security

PoS Agent Memory is LAB software. Production status: NO-GO.

Review status: adversarially tested by the author and QA-tested by other AI models; no independent professional security audit yet.

## Reporting a problem

Please report suspected vulnerabilities privately to the maintainer through [neonai.shop](https://neonai.shop) rather than in a public issue. Include the version, steps to reproduce with synthetic data, and the observed output. Do not include keys, tokens or personal data.

## Known limits

* Rolling back the database, the local witness and the external witness database together is not detected.
* The external witness runs on loopback on the same host; physical separation is not tested.
* The reference gate is for tests and the demo only. It is not Proof-of-Silence.
* No automatic recovery: uncertain effects stay `IN_FLIGHT` for human review.
