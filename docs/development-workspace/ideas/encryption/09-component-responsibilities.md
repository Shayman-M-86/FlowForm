---
title: "9. Component responsibilities"
aliases: ["9. Component responsibilities"]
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

# 9. Component responsibilities

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: data](08-data-architecture.md) · [Next: lifecycle](10-execution-lifecycle.md)

**Status: revised responsibilities, initially hosted in the main API.**

## Access matrix

| Resource/action | Core issuer | Save role | Authorised recovery | Cleanup worker |
| --- | --- | --- | --- | --- |
| Read core relationships/definitions | Yes | No | As authorised | Expired/abandoned session metadata |
| Create session/recovery material | Yes | No | No for ordinary reads | No |
| Sign submission JWT | Yes | No | No | No |
| Verify using public signing keys | As needed | Yes | As needed | As needed |
| Unwrap survey private encryption material | Not needed for normal issuance | No | Yes | No |
| Unwrap survey linkage private key | No: seals to `PK_link` | No | Yes | Yes |
| New session private material/locator | Transient at generation | No private material; locator from JWT | Recovered when authorised | Locator only |
| Plaintext answers | Not needed | Whole current snapshot transiently | Permitted historical snapshots | Not needed |
| Response access | None at session creation | Conditional write; no historical answer reads | Bounded locator reads | Deletes by recovered locator |

## Core issuer

Resolve entry access and identity/link relationships, pin a retained definition
and namespace, generate independent hybrid session keys and a random locator,
protect the private material and locator, and sign one JWT containing the
complete answer definitions.

Protect session private material with the survey's hybrid public key.
Historical survey-private-key decryption is not needed for issuance. Commit
core before exposing usable credentials.

The issuer does not restore abandoned participant answers. New attempts create
new sessions rather than replacing old keys or locations.

## Save endpoint

The dedicated submission-authentication boundary verifies one JWT, validates
the complete snapshot and revision, performs fresh hybrid HPKE encryption and
makes one conditional response upsert. Public verification keys, profiles and
namespace routing come from local configuration.

There is no core dependency, historical answer decryption, KMS call, HMAC
locator derivation, session cache or synchronous core activity write.
The database compares its revision internally; that is not a core lookup.

Ordinary Auth0/staff permission guards may read core and must not run
implicitly on this route. Issuance and historical recovery retain their own
appropriate identity and permission checks.

## Recovery, completion and cleanup

Recovery checks current plaintext-result/export authority before opening
survey and session secrets. A submission JWT does not grant historical result
access. Recovery fetches one snapshot per expected locator and streams
permitted outputs in bounded batches.

Completion is a separate lifecycle operation. Its final-revision and closure
policy must be specified; recording completion in core does not automatically
invalidate existing save JWTs.

Cleanup belongs in a background workflow. It reads session expiry/status,
recovers locators, deletes responses and then removes core recovery material.
It needs `SK_link` access, not answer-decryption authority. It must settle
outstanding write authority before deletion to prevent recreation.

## Placement and isolation

Follow [Claude.md](../../../../backend/CLAUDE.md): feature routes/services coordinate API
operations, feature repositories own explicit queries, capabilities own
reusable crypto, integrations own KMS clients, and `app/workers` owns actual
background cleanup workflows. Calling an HTTP save handler a "worker" does not
make it a background job.

Core constructs configured clients and long-lived dependencies. Transaction
ownership remains explicit; concurrent database tasks do not share an
`AsyncSession`. Do not add wrappers or layers without an actual consumer need.

Shared hosting provides logical separation only. Enforce reduced database
roles, KMS permissions, network reachability and distinct process identities
when compromise isolation is required. A save process must not hold recovery
or signing authority elsewhere in its deployment.

Verification-key and routing updates must not become per-save network/core
lookups. Define startup, unknown-version and rollout failure behaviour locally.
