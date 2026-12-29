---
title: "FlowForm encryption architecture idea"
aliases: ["FlowForm encryption architecture idea"]
document_type: reference
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers: []
related_docs: ["Engineering ideas"]
---

# FlowForm encryption architecture idea

**Status: implemented API contract available as of 8 December 2026.**

The concrete [endpoint contract](../../../project-knowledge/backend/implementation/submission-endpoints.md) and immutable
[profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) take precedence over the exploratory
status notes and open choices below. ORM mappings, issuance, snapshots, completion,
result recovery and retention code now exist; live database/AWS verification and
resource configuration remain separate deployment steps.


Each save replaces one independently encrypted submission snapshot. The browser
sends its complete current answer set, one signed JWT containing the survey's
answer definitions, and a revision. The save endpoint verifies, validates,
encrypts with the session public key, and conditionally writes one response row.

The asymmetric hierarchy uses **hybrid post-quantum encryption**, with X-Wing
(ML-KEM-768 + X25519) as the preferred construction. This applies both to
snapshot encryption and to protecting session private keys with survey public
keys. Pure ML-KEM and classical X25519 alone are not the revised direction.

## The idea at a glance

| Concern | Mechanism |
| --- | --- |
| Who can read a submission? | Independent survey/session hybrid encryption keys; protected private keys in core |
| Where is it stored? | One random 32-byte response locator, sealed to the survey linkage public key in core |
| What may this request write? | One signed JWT authenticating the public key, locator, destination and answer definitions |
| Which snapshot wins? | Atomically accept only an incoming revision strictly greater than the stored revision |
| How does a participant continue elsewhere? | They start a new session; participant resumption is not supported |

Public keys and locators grant no write authority. The JWT grants authority;
encryption protects stored content. The revision orders snapshots within the
single browser session and is not an authorisation credential.

```mermaid
flowchart LR
    Core["Core issuer"] -->|"One signed JWT"| Browser["Participant browser"]
    Browser -->|"JWT + complete answers + revision"| Save["Verify → validate → hybrid encrypt"]
    Save -->|"Conditional upsert: incoming revision > stored"| Response[("One ciphertext row per submission")]
    Core -->|"Session + protected private key and locator"| DB[("Core database")]
    DB --> Recovery["Authorised result recovery"]
    KMS["AWS KMS"] -->|"Unwrap survey material"| Recovery
    Response --> Recovery
```

## Lifecycle

1. Create independent hybrid survey encryption and linkage key pairs. Protect
   both private keys using AWS KMS, each under its own KMS key.
2. Start a session against an immutable survey definition. Generate independent
   hybrid session keys and one random locator. Seal the session private key to
   the survey public key, and the locator to the survey linkage public key.
   Only public keys are used, so starting makes no KMS call.
3. Commit the session and recovery material in core before returning one signed
   JWT carrying the session public key, locator, namespace, protocol, expiry
   and complete answer definitions/constraints.
4. On each save, validate the complete snapshot, perform fresh single-shot
   hybrid HPKE encryption, and insert or update its response row only when the
   incoming revision is newer. Acknowledge success after commit.
5. For authorised results, recover the locator and session private key, fetch
   one row, reconstruct its authenticated context and decrypt the snapshot.
6. Leaving the survey or losing the browser state abandons that session. A new
   browser or new attempt starts a new session. Background workers can later
   delete abandoned data after outstanding write authority has expired.

## Save contract

Saving uses only the request, configured public verification keys, supported
protocol profiles, local routing, a clock and a response-store connection.
There is no core query, historical answer read, private-key recovery, KMS call,
per-session cryptographic cache, or response-store write at session creation.

The database compares durable revisions inside the write statement. This is
compatible with a stateless save handler; it is not a claim that storage has no
state or performs no internal reads.

The browser increments its counter for each new snapshot; retries retain the
same revision. Gaps are allowed. Equal and lower revisions are rejected without
changing the row. There is no expected-revision equality requirement, merging,
or participant answer-restoration operation.

## Storage and boundaries

Core holds identity relationships, pinned definitions, public keys, protected
private keys and protected locators. A response row contains only
`response_locator`, `protocol_version`, `revision` and `encrypted_payload`.
Question identities, states and values are encrypted together.

This intentionally groups all answers in one opaque storage unit. There is no
plaintext identity or core session foreign key in the response store, but the
earlier independent-answer grouping protection no longer applies. The save
endpoint still sees current plaintext. Actual compromise isolation requires
separate process identities; hosting recovery and saves in one monolith does
not enforce that separation.

## Reading guide

| Document | Owns |
| --- | --- |
| [1. Objectives](01-objectives.md) | Goals, constraints and acceptance criteria |
| [2. Threat model](02-threat-model.md) | Roles, compromise scenarios and security limits |
| [3. Key hierarchy](03-key-hierarchy.md) | Hybrid key pairs, linkage protection and ownership |
| [4. Encryption protocol](04-encryption-protocol.md) | Hybrid HPKE, payloads, context and binary framing |
| [5. Cryptographic linkage](05-cryptographic-linkage.md) | Random submission locators and protected recovery |
| [6. Submission authorisation](06-submission-authorisation.md) | One JWT, revisions, retries and expiry |
| [7. Answer validation](07-answer-validation.md) | Complete snapshots and authenticated answer definitions |
| [8. Data architecture](08-data-architecture.md) | Proposed core/response records and conditional writes |
| [9. Responsibilities](09-component-responsibilities.md) | Runtime access, placement and deployment boundaries |
| [10. Execution lifecycle](10-execution-lifecycle.md) | Creation, saving, completion, recovery and cleanup |
| [11. Key lifecycle](11-key-lifecycle.md) | Rotation, deletion, backups and migrations |
| [12. Performance](12-performance.md) | Storage arithmetic, write amplification and measurements |
| [13. Privacy](13-privacy.md) | Grouping, token exposure and telemetry |
| [Decisions](design-decisions.md) | Settled direction, superseded choices and remaining work |

## Repository status

These documents are the revised design contract. The existing
[ORM schema](../../../../backend/app/models/orm/SCHEMA.md), [response mapping](../../../../backend/app/models/orm/encrypted_response.py),
[session mapping](../../../../backend/app/models/orm/submission_session.py) and
[protocol scaffold](../../../../backend/app/capabilities/encryption/protocol.py) still
describe the earlier individual-answer design and must be updated separately.
They are not evidence that this rework is implemented.

The earlier classical profile, HMAC question locators, question segments,
last-committed-write-wins rule and resumption discussions are superseded.
Exact crypto encodings, limits, signing profile and deployment policy remain
open as listed in [decisions](design-decisions.md). Authorised historical
result recovery remains supported; participant resumption does not.
