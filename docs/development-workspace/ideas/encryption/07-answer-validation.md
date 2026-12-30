---
title: "7. Answer validation"
aliases: ["7. Answer validation"]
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

# 7. Answer validation

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: authorisation](06-submission-authorisation.md) · [Next: data architecture](08-data-architecture.md)

**Status: complete-snapshot validation against definitions inside one JWT is
agreed; exact answer vocabulary and omission encoding remain draft.**

## Validation boundaries

Validate the bounded outer request shape first: one JWT, one complete answer
snapshot and one positive revision. After verifying the JWT, validate all
answers against its authenticated answer definitions and constraints. Outer
syntax validation does not establish that token claims are trusted.

```mermaid
flowchart LR
    Shape["Bound request and parse shape"] --> JWT["Verify one JWT"]
    JWT --> Definitions["Interpret authenticated answer definitions"]
    Definitions --> Validate["Validate complete current answer set"]
    Validate --> Encrypt["Encrypt whole snapshot"]
    Encrypt --> Write["Conditional revision upsert"]
```

Use typed, versioned constraints and ordinary boundary models. Do not generate
executable models or evaluate expressions from claims. Answer definitions are
compiled from the immutable survey document when its version is published and
stored with it; the issuer copies them into the JWT, and the save endpoint does
not fetch the document from core. See
[compiled answer definitions](06-submission-authorisation.md#compiled-answer-definitions).

## Answer definitions

The JWT includes all answerable identities and the constraints needed to check
their values. This is the complete validation definition, not necessarily the
survey's presentation/layout document. No separate signature, segment,
validation document or digest binding is required.

| Type | Authenticated constraints | Checks |
| --- | --- | --- |
| Number | Numeric kind, bounds, step and origin | Finite value, exact numeric rules, bounds and step |
| Text | Length bounds and allowlisted format | Defined length unit and format semantics |
| Boolean | Boolean type | Reject strings and numeric substitutes |
| Single choice | Allowed option IDs | Exactly one allowed identifier |
| Multiple choice | Allowed IDs and selection bounds | Membership, uniqueness and count |
| Structured value | Fixed shape, allowed members and child constraints | Required members, forbidden extras, bounded depth and size |
| Date/time | Representation, bounds and timezone policy | Parse and compare under the frozen semantics |

Large allowed-value lists increase JWT bytes on every save. Freeze supported
answer families and token/snapshot limits together.

Specify integer versus scaled-decimal representations, numeric precision and
step origin. Do not rely on floating-point remainder for decimal steps. Reject
non-finite numbers and boolean-as-number coercion. Define text length and
normalisation policy explicitly.

## Replacement semantics

Every save supplies the complete current answer set, including all values the
browser intends to retain. The server never merges a request with an earlier
snapshot and never decrypts historical content to fill gaps.

Proposed state semantics:

- `answered`: a value satisfying the definition.
- `cleared`: no value; explicitly records that an answer was cleared.
- Unanswered: no current value. Freeze whether the wire format uses an explicit
  state or omission for never-answered slots.

If omission is allowed, it means no current answer in the replacement snapshot,
not "keep the previous value". Retaining cleared versus never-answered
distinctions requires explicit state in the plaintext format. Freeze the exact
representation before implementation.

Reject duplicate question/instance identities, unknown identities, unexpected
fields and invalid states. Stable instance identities are still required for
repeated questions, grids or loops even though they no longer derive addresses.

The browser holds the working snapshot only for the active attempt. There is
no restoration after losing that state; starting again creates a new session.
An empty or partial snapshot is valid during editing if its supplied values
satisfy their constraints.

## Whole-snapshot checks and completion

Receiving all answers permits static cross-answer checks and deterministic
branch consistency where their complete rules are authenticated in the JWT.
It does not prove which UI path a person actually visited or permit checking
live quotas, remote facts or current core lifecycle status.

Requiredness is checked by the respondent's client only. Answer definitions do
not carry it, and neither saves nor completion enforce it, so a required
question can be unanswered or cleared in any stored snapshot.

JWT definitions authorise the answer slots they describe. Browser hiding alone
does not remove write authority. Reject unsupported rule forms rather than
evaluating arbitrary client-provided expressions.

## Open decisions

Freeze constraint names, state/omission encoding, repeated-instance semantics,
integer/decimal precision, supported types, static cross-answer rules and
conformance fixtures. Preserve the pinned definition for historical
interpretation even after publication changes. Stateless saving requires that
every rule used on this path be carried by the verified JWT or fixed profile.
