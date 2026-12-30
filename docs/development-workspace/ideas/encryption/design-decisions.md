---
title: "Design decisions and open questions"
aliases: ["Design decisions and open questions"]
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

# Design decisions and open questions

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md)

**Status: implementation decisions frozen 8 December 2026.**

See the [endpoint contract](../../../project-knowledge/backend/implementation/submission-endpoints.md) and
[profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) for the implemented choices, wire formats,
limits and remaining deployment checks. The tables below preserve the design
rationale; earlier "not implemented"/"still needed" notes are historical.


## Current design decisions

| Concern | Decision | Owner |
| --- | --- | --- |
| Save unit | Complete current submission snapshot on every save; no partial-answer merging | [Objectives](01-objectives.md) |
| Asymmetric encryption | Hybrid post-quantum/traditional encryption throughout survey and session hierarchy; X-Wing preferred | [Keys](03-key-hierarchy.md), [protocol](04-encryption-protocol.md) |
| Preferred concrete suite | X-Wing / HKDF-SHA256 / AES-256-GCM, pending exact profile/library/encoding freeze | [Protocol](04-encryption-protocol.md) |
| Hybrid key representation | FlowForm-specific, not standard X-Wing: private = ML-KEM-768 seed (64) ‖ X25519 scalar (32), 96 bytes; public = ML-KEM-768 key (1,184) ‖ X25519 key (32), 1,216 bytes; both survey and session keys | [Protocol](04-encryption-protocol.md) |
| Survey hierarchy | Independent hybrid survey pair protects complete independent hybrid session private material; KMS protects survey secrets | [Keys](03-key-hierarchy.md) |
| Linkage | One independently random 32-byte response locator per session, sealed in core to the survey's hybrid linkage public key `PK_link`; `SK_link` is KMS-protected under its own key (12 December 2026, replacing symmetric `K_link`) | [Linkage](05-cryptographic-linkage.md) |
| Session start inputs | Resolution signs the version's compiled definitions, the key version and the SHA-256 digest of both public keys into the survey access token, and caches both public keys in the shared Rust cache by survey ID and key version; start uses the cache, reads the key version only on a miss, and accepts only keys matching the signed digest. No KMS call at start (12 December 2026) | [Lifecycle](10-execution-lifecycle.md) |
| JWT | One asymmetrically signed JWT containing key, locator, namespace, protocol, expiry and all answer definitions; the definitions are one compressed claim compiled at publish (10 December 2026) | [Authorisation](06-submission-authorisation.md) |
| Answer identities | Integer keys scoped to one survey version: fields 1..65535, options/prompts/matches 0..255 within their field; readable field ids compare across versions | [Authorisation](06-submission-authorisation.md) |
| Requiredness | Respondent client only; not in definitions, not checked on save or completion | [Validation](07-answer-validation.md) |
| Validation | Full-snapshot validation using authenticated JWT definitions; changing values remain outside JWT | [Validation](07-answer-validation.md) |
| Response row | response_locator, protocol_version, clear revision, opaque encrypted_payload; one current row per submission | [Data](08-data-architecture.md) |
| Revision order | Accept any positive revision strictly greater than stored; gaps allowed; equal/lower is an error | [Authorisation](06-submission-authorisation.md) |
| Persistence | One conditional upsert, no separate application read; accepted revision and ciphertext commit together | [Data](08-data-architecture.md) |
| Revision integrity | Bind the clear revision into HPKE context with purpose, protocol, namespace and locator | [Protocol](04-encryption-protocol.md) |
| Retry | Same snapshot/revision; no equal-revision success replay or exactly-once acknowledgement promise | [Authorisation](06-submission-authorisation.md) |
| Participant resumption | None; lost/abandoned browser state or another browser starts a new independent session | [Lifecycle](10-execution-lifecycle.md) |
| Abandoned data | Retained until background cleanup; no synchronous core activity write on saves | [Lifecycle](10-execution-lifecycle.md) |
| Cleanup | Settle outstanding write authority, recover locator, delete response, then remove core recovery material | [Key lifecycle](11-key-lifecycle.md) |
| Historical results | Separately authorised recovery opens one locator and one snapshot per session; batch across sessions | [Lifecycle](10-execution-lifecycle.md) |
| Response metadata | No identity/session/survey/question IDs, public-key fingerprints, JWT IDs or required updated_at | [Privacy](13-privacy.md) |
| Placement | Initially main API with a dedicated save-authorisation path; actual compromise isolation needs separate deployment roles | [Responsibilities](09-component-responsibilities.md) |

## Superseded choices

These are historical alternatives, not additional supported save contracts:

| Earlier design | Revised replacement |
| --- | --- |
| One independently encrypted row per answer | One complete encrypted snapshot per submission |
| Classical X25519-only encryption at survey/session layers | Hybrid post-quantum/traditional encryption at both layers |
| Pure ML-KEM as the selected PQ option | Hybrid construction preferred; pure ML-KEM retained only for arithmetic comparisons |
| Random K_address and question HMACs | One random response locator; no derivation |
| Protected addressing-secret column | Protected response-locator column |
| JWT plus individually signed CBOR/COSE question segments | One JWT containing all answer definitions |
| Separate signed validation document or digest binding | Definitions directly inside the JWT |
| Last committed write wins | Highest accepted revision wins under atomic comparison |
| Expected-revision equality / next revision only | Incoming revision strictly greater than stored; gaps allowed |
| Equal-revision idempotent success | Equal revision is an error with no row change |
| Participant restoration / cross-browser continuation | New independent session; old attempt abandoned |
| Question enumeration to locate results/deletion targets | Recover one random locator per session |
| Independent-answer grouping privacy | Explicit whole-submission grouping in an opaque row |

## Retained architecture

Core owns identity, pinned definitions and protected recovery material. Session
creation writes core atomically and returns no usable JWT before commit; it
does not write the response store.

The save endpoint needs neither core reads nor historical decryption, signing
secrets, KMS calls, per-session caches or synchronous core activity writes.
A conditional database revision comparison is compatible with that contract.

Survey key versions remain append-only with independent hybrid encryption and
linkage pairs and immutable KMS references. Restrictive ownership/deletion
relationships preserve recovery material until response deletion finishes.
Each namespace resolves through configured routing. Durable protocol versions
remain immutable.

There is still no immediate per-session revocation or automatic completion
closure. Recording lifecycle state in core does not revoke a signed JWT.
Authorised result recovery remains separate from participant write authority.

## Implementation gap

The existing [ORM schema](../../../../backend/app/models/orm/),
[encrypted answer mapping](../../../../backend/app/models/orm/encrypted_response.py),
[session mapping](../../../../backend/app/models/orm/submission_session.py),
[survey key mapping](../../../../backend/app/models/orm/survey_key.py) and
[protocol scaffold](../../../../backend/app/capabilities/encryption/protocol.py) have
not been changed as part of this documentation rework.

The next model/schema work must replace per-answer response records with
snapshot records and a positive clear revision, replace protected addressing
secrets with protected locators, and describe complete hybrid public/private
material at both hierarchy levels. Remove classical fixed-length assumptions
and HMAC addressing-profile fields from the corresponding protocol scaffold.
Exact names, constraints and migrations belong to that implementation step.

Do not describe the old draft profile 1 as an implemented or immutable hybrid
format. Choose/finalise its replacement only after the wire contract is frozen.

## Decisions still needed

| Decision | Why it matters | Owner |
| --- | --- | --- |
| Exact hybrid draft/profile, library and identifiers | X-Wing is preferred, but interoperability requires a precise frozen construction | [Protocol](04-encryption-protocol.md) |
| Key-protection context bytes | Session-key and locator protection must bind the agreed context exactly; key representation is decided | [Protocol](04-encryption-protocol.md) |
| JOSE signing profile, verification-key distribution, TTL/skew | Encryption choices do not decide token authentication | [Authorisation](06-submission-authorisation.md) |
| JWT/survey/snapshot bounds and revision transport encoding | Repeated full definitions, bounded work and exact integer precision | [Authorisation](06-submission-authorisation.md), [performance](12-performance.md) |
| Answer vocabulary and omission/clear/instance semantics | Complete replacement must have unambiguous content | [Validation](07-answer-validation.md) |
| Completion authority, final revision and closure | Core state and outstanding save credentials have separate timelines | [Lifecycle](10-execution-lifecycle.md) |
| Optional active-browser credential refresh | If needed, preserve keys/locator/revisions and record outstanding authority expiry; no participant resumption | [Authorisation](06-submission-authorisation.md) |
| Entry-link/session-start acknowledgement loss | Revision ordering handles snapshots, not duplicate session issuance | [Lifecycle](10-execution-lifecycle.md) |
| Retention, cleanup selection and crash recovery | Abandoned data must remain locatable until deletion | [Key lifecycle](11-key-lifecycle.md) |
| Physical schema, SQL privileges, routing and migrations | Conditional writes and historical recovery must preserve their boundaries | [Data](08-data-architecture.md) |
| Process/IAM separation and plaintext-result permission | Logical modules alone do not enforce compromise isolation | [Responsibilities](09-component-responsibilities.md) |
| Telemetry, exports, backups and any padding | Correlation and historical ciphertext copies remain observable | [Privacy](13-privacy.md) |

## Completion evidence

Before calling the protocol implementation-ready, retain exact byte fixtures,
library/independent-vector results, negative JWT/key/context cases and restored
hybrid-key recovery checks. Exercise concurrent revisions, gaps, equal/lower
errors, acknowledgement loss and cleanup after credential expiry.

Verify a middleware-inclusive cold-save trace has no core reads or key
recovery, and benchmark realistic complete snapshots, repeated JWTs, hot-row
writes and bulk recovery. The feasibility probe discussed during design does
not substitute for protocol conformance or application tests.

## References

- [RFC 9180: HPKE](https://www.rfc-editor.org/rfc/rfc9180.html).
- [PQ and hybrid algorithms for HPKE, draft](https://datatracker.ietf.org/doc/draft-ietf-hpke-pq/).
- [X-Wing hybrid KEM, draft](https://datatracker.ietf.org/doc/draft-connolly-cfrg-xwing-kem/).
- [RFC 8725: JWT best current practices](https://www.rfc-editor.org/rfc/rfc8725.html).
- [RFC 8949: CBOR](https://www.rfc-editor.org/rfc/rfc8949.html).
- [cryptography HPKE API](https://cryptography.io/en/50.0.2/hazmat/primitives/hpke/).
