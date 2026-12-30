---
title: "2. Threat model and trust boundaries"
aliases: ["2. Threat model and trust boundaries"]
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

# 2. Threat model and trust boundaries

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: objectives](01-objectives.md) · [Next: key hierarchy](03-key-hierarchy.md)

**Status: revised proposal.** Logical roles require actual process, IAM,
database and telemetry boundaries to resist process compromise.

## Roles

| Role | Trusted responsibility and access |
| --- | --- |
| Participant/browser | Holds one bearer JWT, public key, locator, complete plaintext working answers and revision counter; input remains untrusted |
| Core issuer | Resolves entry access, pins definitions, generates/protects independent session keys and locator, signs JWT |
| Save endpoint | Verifies JWT, validates the whole snapshot, encrypts with a public key and conditionally writes responses; sees current plaintext |
| Authorised recovery | Checks result permissions, reads core/response material, unwraps keys and returns permitted historical plaintext |
| Cleanup worker | Selects expired/abandoned sessions, recovers locators and deletes responses; needs no answer decryption authority |
| Response database | Stores opaque snapshot payloads, random locators, revisions and protocol versions |

TLS protects transport. The issuer is trusted to bind the correct public key,
locator, destination and answer definitions into the JWT. Public-key encryption
and opaque addresses do not independently grant write authority.

## Compromise scenarios

**Response-store disclosure:** exposes complete-submission ciphertexts,
locators, revisions, lengths and access patterns. Values and question
identities remain encrypted. All answers in one row are explicitly grouped.

**Core disclosure without KMS access:** exposes identity/survey/session
relationships, public keys and protected recovery material. Linkage protection
is intended to conceal the locator; key wrapping protects session private keys.
Captured JWTs independently disclose their locators and survey definitions.

**Save-process compromise:** exposes every submitted snapshot in plaintext,
including unchanged answers retransmitted on later saves. The process should
have no historical decryption authority. Its database credentials can still
permit corruption or arbitrary high revisions outside the honest verifier.
Public keys also permit an attacker to produce new ciphertext.

**Issuer/signing-key compromise:** permits forged write authority and
substitution of future recipient keys. Survey-private-key recovery is not
required for ordinary issuance, but issuance remains security-critical.

**Recovery-role or survey-private-key compromise:** exposes historical sessions
within that hierarchy. Hybrid encryption does not provide forward secrecy
after recipient-private-key compromise. Shared KMS permissions may widen scope
beyond one survey.

## Hybrid confidentiality

Use a supported hybrid post-quantum/traditional KEM, preferably X-Wing, at
every asymmetric encryption layer. Encrypting snapshots with a hybrid key
while wrapping their private keys using classical-only X25519 would leave a
classical route to those private keys in captured core material.

Symmetric KMS wrapping and AES-256-GCM linkage protection have separate roles;
they do not need an additional asymmetric component merely to match the
hybrid key hierarchy. See [protocol](04-encryption-protocol.md) for the exact
profile work still required.

Hybrid encryption at rest does not automatically upgrade TLS or JWT signatures.
The signing profile and transport policy require their own decisions; do not
claim post-quantum authentication from the encryption KEM.

## Integrity and operational limits

HPKE base mode protects ciphertext integrity and context, but does not prove
which authorised participant or server wrote a row. The increasing revision
rule prevents honest delayed requests from replacing a higher committed
revision. It does not detect a malicious database restoring an older row and
revision together, or prevent a valid bearer credential from submitting a very
large allowed revision.

The browser is the source of snapshot order. There is no trusted browser-state
history, multi-browser merge, or restoration service. Starting again creates a
new session rather than replacing the abandoned session's recovery material.

The main API initially hosts issuer, save and recovery responsibilities in one
process. Function-level separation does not isolate a compromised process from
credentials held elsewhere in that process. See
[responsibilities](09-component-responsibilities.md).
