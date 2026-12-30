---
title: "5. Cryptographic linkage"
aliases: ["5. Cryptographic linkage"]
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

# 5. Cryptographic linkage

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: encryption](04-encryption-protocol.md) · [Next: authorisation](06-submission-authorisation.md)

**Status: one random protected response locator per session is agreed.**

## Locator creation

Generate an independent cryptographically random 32-byte `response_locator`
when creating the session. It is the address of that session's one current
encrypted snapshot. It is not derived from a session UUID, participant,
question identity or revision.

Seal the locator to the survey's independent hybrid linkage public key
`PK_link`, with the contextual HPKE contract in
[protocol](04-encryption-protocol.md). Store only the protected locator with
the core session, and sign its plaintext value into the single submission JWT.
Sealing needs only the public key, so issuance holds no linkage secret; only
`SK_link`, protected by its own KMS key, opens the locator.

```mermaid
flowchart LR
    Random["CSPRNG: 32-byte locator"] --> Protect["Seal to survey PK_link"]
    Protect --> Core[("Protected locator in core session")]
    Random --> JWT["Signed JWT: authorised locator"]
    JWT --> Save["Save endpoint"]
    Save --> Response[("Locator → current snapshot")]
    Core --> Recovery["Authorised locator recovery"]
    Recovery -->|"One lookup"| Response
```

The old `K_address`, per-question HMACs, addressing derivation version and
per-question signed locators are removed from this design. There is no
persisted list of question locations and no response-side session-start row.

## Save and result lookup

The save endpoint takes the locator only from the verified JWT. It neither
decrypts the protected core locator nor checks how the issuer generated it.
The revision changes on accepted saves; the locator remains the same for the
lifetime of that session.

Authorised result recovery opens the protected locator using `SK_link` and
fetches one response record. It does not enumerate question UUIDs or derive
answer addresses. The pinned immutable definition is still needed to interpret
and validate the decrypted answers.

A missing row means no current stored snapshot exists. An existing row can
contain an empty or partially answered submission. Neither proves that an
earlier attempted request succeeded or failed.

## Authority and privacy

The locator is an address, not a credential. Possession of it or of a public
encryption key does not grant write authority; the signed JWT does.
Participants and services capturing the JWT learn the locator directly.
Protecting it in core only conceals linkage from a core-only observer without
access to `SK_link` or captured credentials. A process that can start
sessions holds only `PK_link`, so it cannot open other sessions' locators.

All answers in a response row are intentionally grouped into one opaque
submission. The row still contains no identity, survey ID, core session UUID
or question UUID in cleartext. See [privacy](13-privacy.md).

## Routing and lifecycle

Authenticate a logical response-store namespace in the JWT and retain it in
core. Resolve it through local configuration, never a request-provided DSN,
URL, schema or table name. Locator uniqueness is scoped to that namespace.

Reprotecting the same locator to a rotated `PK_link` keeps its address
stable. Replacing the locator requires moving the response and transitioning
write credentials, so it is not ordinary rotation.

There is no participant resumption. Starting again generates a new independent
locator and keys, leaving the previous session for retention/cleanup.
Cleanup workers must recover and retain the old locator until response
deletion is complete, and must wait for outstanding write authority to expire
or be invalidated before deleting a row that could otherwise be recreated.
