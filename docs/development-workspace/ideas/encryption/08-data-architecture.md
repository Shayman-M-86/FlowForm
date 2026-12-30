---
title: "8. Data architecture"
aliases: ["8. Data architecture"]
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

# 8. Data architecture

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: validation](07-answer-validation.md) · [Next: responsibilities](09-component-responsibilities.md)

**Status: revised target records. ORM/schema changes are the next separate step.**
The current [schema](../../../../backend/app/models/orm/),
[session mapping](../../../../backend/app/models/orm/submission_session.py),
[survey-key mapping](../../../../backend/app/models/orm/survey_key.py) and
answer mapping (`../../../app/models/orm/encrypted_answer.py`) still represent
the earlier design.

## Core relationships

Core retains project, survey, version, participant/link and session ownership.
The immutable definition currently lives in `SurveyVersion.content`; this
rework does not require a relational question table.

```mermaid
erDiagram
    PROJECT ||--o{ SURVEY : owns
    SURVEY ||--o{ SURVEY_VERSION : versions
    SURVEY ||--o{ SURVEY_KEY_VERSION : protects
    SURVEY ||--o{ SUBMISSION_SESSION : collects
    SURVEY_VERSION ||--o{ SUBMISSION_SESSION : pins
    SURVEY_KEY_VERSION ||--o{ SUBMISSION_SESSION : wraps_recovery_material
    PROJECT_SUBJECT o|--o{ SUBMISSION_SESSION : associates
```

| Core record | Revised contents |
| --- | --- |
| Survey key version | Survey/version ownership, immutable protocol, hybrid public key, protected complete hybrid private material, independent hybrid linkage public key and protected linkage private material, separate immutable KMS references, creation/retirement metadata |
| Submission session | Identity/ownership and pinned survey version, status/timestamps/expiry, response-store namespace, survey key-version reference, protocol, hybrid session public key, protected complete session private material, protected random response locator |

Write the core session and its recovery material atomically before returning
the JWT. Preserve same-project/same-survey composite ownership constraints.
Retirement stops new issuance without removing historical recovery.

Replace `protected_addressing_secret` with a purpose-specific
`protected_response_locator`. There is no session HMAC key or addressing
derivation format. Core stores neither the plaintext locator nor an
answer-locator list, and saves write no core activity event or counter.

## Response record

Proposed table name: `encrypted_responses`. Each response store is a namespace.

| Column | Proposed type and meaning |
| --- | --- |
| `response_locator` | `BYTEA`, exactly 32 bytes, primary key |
| `protocol_version` | Positive `SMALLINT`, immutable supported snapshot profile |
| `revision` | Positive `BIGINT`, cleartext for atomic ordering |
| `encrypted_payload` | Nonempty `BYTEA`, hybrid HPKE encapsulation followed by ciphertext/tag |

One row is the latest accepted complete snapshot for one submission. There is
no response envelope, foreign key, core session identifier, survey/question
identifier, recipient public key, fingerprint or JWT identifier in this table.
Question identities, states and values are encrypted together.
No `updated_at` is required by the baseline.

If namespaces share one physical table, the primary key must instead include
`(store_namespace, response_locator)`. A namespace is shared infrastructure
routing, not an identity or per-session partition.

## Atomic revision write

Illustrative PostgreSQL, not a migration or implemented repository query:

```sql
INSERT INTO encrypted_responses
    (response_locator, protocol_version, revision, encrypted_payload)
VALUES
    (:response_locator, :protocol_version, :revision, :encrypted_payload)
ON CONFLICT (response_locator) DO UPDATE
SET protocol_version = EXCLUDED.protocol_version,
    revision = EXCLUDED.revision,
    encrypted_payload = EXCLUDED.encrypted_payload
WHERE EXCLUDED.revision > encrypted_responses.revision
RETURNING revision;
```

An absent row accepts any valid positive revision. Existing rows accept any
strictly greater revision, with gaps allowed. An equal/lower revision returns
no row, changes nothing and maps to a conflict error. There is no
expected-revision equality check and no separate application read. The
statement returns only the accepted revision, never historical answer content.
The transaction owner commits before issuing a success acknowledgement.

The request's protocol/public key/locator are authenticated by its JWT, and the
revision is bound into the HPKE context. Comparison is not possible if revision
exists only inside ciphertext. Keep revision and payload in one atomic write.

Review the exact SQL and database privileges together. Conditional upserts and
`RETURNING` may require limited column `SELECT` privileges; "no application
reads" does not mean the database avoids inspecting its own current revision.

## Retrieval

Recover the locator and session private material from core, fetch one row and
open its snapshot with the expected namespace/protocol/revision context.
Question enumeration is not needed to locate data.

No row means no current stored snapshot. One existing snapshot can contain
unanswered, cleared or partial answers. Validate decoded identities and states
against the pinned definition. Batch lookups across many sessions remain
possible; "one lookup" describes one session, not an N+1 query requirement.

## Routing, cleanup and retention

Resolve signed logical namespaces through locally configured pools/partitions.
Retain historical routing across migrations. Do not accept request DSNs or
arbitrary table/schema names.

Abandoning a browser does not delete its response synchronously. A cleanup
worker selects sessions under the retention/expiry policy, waits for outstanding
write credentials to expire or be invalidated, opens their protected locators,
deletes response rows, then removes core recovery material.

Keep restrictive ownership/deletion relationships so a survey/project cascade
cannot destroy the only locator before response deletion. Retain recoverable
workflow state for retries across the two databases.

The save path supplies no core `last_activity_at`. Select cleanup by known
session expiry/status and a defined retention window, not an assumed per-save
core heartbeat. One live row does not remove earlier ciphertext from WAL,
replicas or backups; their retention remains separately governed.
