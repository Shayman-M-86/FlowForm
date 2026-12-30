---
title: "10. Execution lifecycle"
aliases: ["10. Execution lifecycle"]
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

# 10. Execution lifecycle

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: responsibilities](09-component-responsibilities.md) · [Next: key lifecycle](11-key-lifecycle.md)

**Status: revised sequencing; exact wire formats and completion policy remain draft.**

## Survey creation and publication

Generate an independent hybrid survey encryption pair and a separate hybrid
linkage pair. Protect both private keys through KMS using distinct purposes,
separate KMS keys and immutable version references.

Retain an immutable published definition with stable question/instance
identities and supported answer constraints. New publication must not mutate
definitions used by existing sessions. Whether key generation is eager or
lazy remains an implementation choice; material must exist before issuance.

## Session creation

```mermaid
sequenceDiagram
    participant Browser
    participant Core as Core issuer
    participant Cache as Rust public-key cache
    participant DB as Core database
    Browser->>Core: Resolve link or public survey
    Core->>DB: Entry access, published version, definitions, active key's public keys
    Core->>Cache: Public keys by survey ID and key version
    Core-->>Browser: Access token: pinned ids, identity plan, definitions, key version, digest
    Browser->>Core: Start new survey attempt
    Core->>Cache: Public keys by survey ID and key version; verify signed digest
    opt Miss, or digest differs
        Core->>DB: Pinned key version's public keys
        Core->>Cache: Refill
    end
    Note over Core: Generate hybrid session pair + random response locator
    Note over Core: Seal private material to PK_survey and locator to PK_link
    Core->>DB: One atomic statement: current checks + identity + recognition + link + session
    DB-->>Core: Committed
    Core-->>Browser: Submission JWT + credentials + committed recognition cookie
```

The browser receives no private material or symmetric encryption secret.
There is no response-store write at session creation. Generate/sign internally
before commit if useful, but do not return a usable JWT until core commits.

A lost session-start acknowledgement still needs an explicit policy for
single-use links and duplicate issuance. This is separate from snapshot retries
and must not overwrite recovery material for an already created session.

## Saving a complete snapshot

1. The browser creates a complete current snapshot and assigns a new increasing
   revision. Later requests may skip revision numbers. A retry keeps the same
   revision and content.
2. Send the JWT, complete answers and revision together.
3. The save endpoint verifies JWT authority and validates all supplied values
   against its authenticated answer definitions, with bounded parsing.
4. Encrypt the entire snapshot with the session hybrid public key using fresh
   encapsulation and context containing namespace, locator, protocol and revision.
5. Execute one conditional upsert: insert if absent, otherwise replace only
   when the incoming revision is strictly greater than stored.
6. Commit before acknowledging the accepted revision. Equal/lower revisions
   cause no change and return a conflict error.

```mermaid
sequenceDiagram
    participant Browser
    participant Save as Save endpoint
    participant Response as Response database
    Browser->>Save: JWT + full snapshot, revision 12
    Note over Save: Verify → validate → fresh hybrid encryption
    Save->>Response: Insert or update if 12 > stored revision
    Response-->>Save: Accepted revision 12; transaction commits
    Save-->>Browser: Saved revision 12
    Browser->>Save: Delayed snapshot revision 10
    Save->>Response: Conditional write: 10 is not newer
    Response-->>Save: No row changed
    Save-->>Browser: Conflict
```

The server retrieves no prior answer values, keys or core session state. An
empty/partial snapshot replaces prior content according to its explicit
states/omission rules; it is never interpreted as a partial patch.

| Failure | Outcome |
| --- | --- |
| Invalid/expired JWT or invalid snapshot | Reject before persistence |
| Encryption failure | No response write |
| Response transaction fails | No success acknowledgement |
| Equal/lower revision | No update; conflict error |
| Commit succeeds but acknowledgement is lost | Same-revision retry is rejected; the original may already be saved |

A conflict after acknowledgement loss is not proof of data loss. The protocol
does not turn equal revisions into successful duplicate acknowledgements.

## Completion

Completion is a separate stateful operation with its own authority. Before
implementation, define which stored final revision it accepts, how it
establishes requiredness, and how saves racing with completion are treated.

The whole snapshot makes static completeness checks possible when the trusted
operation has the authenticated definition and final answer set. It does not
make core completion status visible to a stateless save endpoint.

Marking completion in core does not revoke an unexpired JWT. Immediate closure
would require an additional gate. Preserve this limit rather than implying
that a "final save" automatically blocks later higher revisions.

## Abandonment and no participant resumption

There is no participant restoration endpoint or cross-browser continuation.
Walking away, losing browser state or starting in a new browser abandons the
old attempt; starting again creates new keys, locator and session.

The previous ciphertext remains stored until retention/cleanup removes it.
The save endpoint need not detect browser departure or synchronously mark
abandonment in core. A background workflow can later select eligible sessions
from known expiry/status and retention policy; saves do not maintain a core
activity timestamp.

## Authorised result recovery

1. Enforce current permission for plaintext results or export.
2. Read core sessions, pinned definitions, namespaces and recovery material,
   grouped by immutable key versions.
3. Unwrap required survey hybrid encryption and linkage private material through KMS.
4. Recover each session's complete hybrid private material and its random locator.
5. Fetch one current response row per session, batching across sessions.
6. Check protocol agreement, reconstruct context including stored revision,
   authenticate/decrypt and validate the complete plaintext snapshot.
7. Stream permitted results, release secrets and retain only redacted audit facts.

This is authorised historical result recovery, not participant resumption.

## Background cleanup and deletion

Stop any future credential issuance for the session and wait until outstanding
write JWTs expire or are invalidated. Keep a conservative durable authority
expiry bound if active-browser refresh is later introduced.

Recover the locator, delete the response row and retry partial failures safely.
Only then remove core recovery material. No cross-database cascade is assumed.
Keep enough protected workflow state to retry after a crash without exposing
locators in unrestricted logs. Backup retention is owned by
[key lifecycle](11-key-lifecycle.md).
