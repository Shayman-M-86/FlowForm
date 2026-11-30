# 1. Architectural objectives

[Overview](README.md) · [Next: threat model](02-threat-model.md)

**Status: proposed.** This section owns goals and acceptance criteria, not the
wire formats used to meet them.

## Primary objective

Accept each answer using only the request's authenticated authorisations,
configured public verification keys, local validation and encryption, and one
response-store write transaction. The answer save endpoint must not retrieve
session state, survey content, historical cryptographic keys, or answer values.

The first deployment is part of the Litestar main API. The same responsibility
can later run in a separately permissioned process without changing its token
or ciphertext contracts. Separate deployment is an option, not a prerequisite.

## Baseline constraints

The work is deliberately distributed across three different operations:

```mermaid
flowchart LR
    subgraph Issue["Session creation"]
        Prepare["Read core definition<br/>Generate and protect secrets<br/>Sign question capabilities"]
    end
    subgraph Ingest["Every answer save"]
        Execute["Verify → validate<br/>Encrypt → upsert"]
    end
    subgraph Recover["Authorised results"]
        Read["Unwrap keys<br/>Reconstruct locators<br/>Fetch and decrypt answers"]
    end
    Prepare -->|"Tokens carried by participant"| Execute
    Execute -->|"Stored ciphertext"| Read
```

- Generate independent survey and session encryption key pairs.
- Keep session private keys and addressing secrets protected in core.
- Perform no response-database write when starting a session.
- Distribute only a session public encryption key and per-question signed
  capabilities to the participant.
- Preserve deterministic, recoverable answer locations without explicit
  response-side session grouping.
- Persist one current ciphertext per answer slot.
- Pin validation and recovery to the session's immutable survey version.
- Require separate authorisation for historical decryption and exports.

“Quick public-key encryption” is a performance goal. The proposed hybrid scheme
still performs asymmetric work per save, so speed relative to the previous
cached symmetric design must be measured.

## Acceptance criteria

| Property | Evidence needed before implementation is considered complete |
| --- | --- |
| Session-independent saves | Trace a cold save with all session caches empty; no core reads or key-recovery calls occur |
| Correct authority | Wrong signatures, token purposes, audiences, expiry, and session bindings are rejected |
| Recoverable records | Reconstruct locators and decrypt after restarting every process |
| Context integrity | Swapping a stored answer to another locator fails recovery checks |
| Current-answer semantics | Concurrent saves preserve one row per locator under the selected conflict policy |
| Independent recovery | Old sessions remain readable through their recorded key and protocol versions |
| Deployment isolation | A separately deployed save role has neither core access nor KMS decryption authority |
| Bounded processing | Oversized tokens, deeply nested inputs, and excessive constraint collections are rejected |

## Scope limits

The baseline does not promise immediate per-session revocation, strict
idempotency, cross-answer validation, trustworthy client-side branching,
automatic rejection after completion, or complete unlinkability. Those limits
belong to their owning sections and must not disappear from product claims.

There is no performance target in the supplied requirements. Establish token
size limits, survey-size limits, throughput targets, and tail-latency budgets
using the measurements in [performance](12-performance.md).
