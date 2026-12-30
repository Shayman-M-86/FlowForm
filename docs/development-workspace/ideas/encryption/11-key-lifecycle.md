---
title: "11. Key lifecycle and recovery"
aliases: ["11. Key lifecycle and recovery"]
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

# 11. Key lifecycle and recovery

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: execution](10-execution-lifecycle.md) · [Next: performance](12-performance.md)

**Status: revised lifecycle requirements; retention periods and usage budgets
remain open. Participant resumption is excluded.**

## Versioning

Record immutable survey key versions, protocol profiles and signing-key
identifiers. Survey versions hold the hybrid encryption pair and independent
hybrid linkage pair with separate KMS references. New sessions use active material;
historical recovery uses recorded versions.

The protocol covers the hybrid KEM/KDF/AEAD, complete private/public key
encodings, key/locator protection, snapshot format, authenticated context and
validation rules. It no longer needs an HMAC addressing derivation version.
Do not modify a profile after it has produced durable data.

Both survey and session asymmetric layers must use the selected hybrid
post-quantum construction. Updating only the leaf snapshot encryption leaves
classical-only private-key wrapping as a route to historical decryption.
Rewrapping later does not secure old copies already captured under a weaker
scheme.

## Rotation effects

| Material | Existing data |
| --- | --- |
| KMS wrapping root | Preserve decryption access or reprotect survey secrets; automatic root rotation does not rewrite application data |
| Survey hybrid encryption pair | Keep old protected private material, or hybrid-rewrap the same session private material with an explicit context/version transition |
| Survey linkage pair | Keep old protected private key, or open and reseal the same locator to the new `PK_link` so its response address stays stable |
| Session hybrid private material | Retain for the session; replacing either required component needs explicit snapshot re-encryption and write-authority transition |
| Response locator | Preserve; replacing it means moving the response row and transitioning credentials |
| JWT signing key | Distribute new trusted verification keys; retain old ones through the allowed validity/skew window unless revoking |

A survey version groups encryption and linkage material while keeping their
secrets independent. Rotating only one may copy the unchanged protected
material into the next version with compatible contextual references.

Reprotection must atomically preserve the versions and contexts needed to open
each secret. Cross-store moves or live-session re-encryption need a defined
write-quiescence/transition protocol, not an ordinary overwrite that bypasses
revision ordering.

## Expiry and abandoned sessions

No participant answer restoration or cross-browser resumption is supported.
New attempts get new sessions, keys and locators. Abandoned data remains until
a worker applies the retention policy.

Select cleanup candidates from known session expiry/status and retention
windows. The save path does not update core activity timestamps. Browser
departure is not a reliable synchronous signal.

Credential refresh for an active browser is an optional unresolved lifetime
policy, not a resumption mechanism. If added, retain an authority expiry bound
that accounts for every issued token, clock skew and in-flight writes.

## Deletion sequence

1. Prevent further credential issuance for the target session.
2. Wait until outstanding write authority expires, including skew/in-flight
   handling, or apply an explicit invalidation gate.
3. Recover and retain the locator using `SK_link`.
4. Delete the response row; retry failures or an already-missing row safely.
5. Remove core recovery material only after required response deletion.
6. Apply the separate backup/replica/export retention policy.

This permits cleanup without decrypting answer content. Removing core state
first neither revokes a JWT nor guarantees that ciphertext can still be found.
A valid credential could recreate a deleted row, which is why authority must be
settled before deletion.

Cryptographic erasure requires accounting for all private components, backups,
replicas, exports and process memory. Deleting the only locator copy can
prevent future enumeration without erasing ciphertext. Deleting private keys
can prevent decryption while retained JWTs still expose the address.

## Backup and disaster recovery

Full recovery needs:

- Core session ownership, protected locators and complete protected hybrid
  private material with immutable version/context references.

- Retained survey definitions for interpretation.
- Response snapshots including their clear revision and protocol columns.
- Historical namespace routing, available KMS keys/permissions and compatible
  protocol/library decoders.

Question enumeration is no longer required for locating a snapshot, but its
definition still matters for interpreting it. A response-only backup cannot
reconstruct identities; core alone cannot recreate missing answer ciphertext.

Restore tests must include sessions with no row, partial/cleared answers,
abandoned sessions, revision gaps and retired hybrid key versions. Restore
ciphertext and revision together. A database rollback of both may be
cryptographically valid; detecting that requires separate durable evidence.

## Recovery after compromise

Distinguish signing, linkage, storage and decryption exposure. Rotate affected
authority and decide whether relocation or re-encryption is necessary.
Rewrapping does not undo exposure of plaintext private material. Hybrid
encryption does not provide forward secrecy after recipient-key compromise.

Before deployment choose retention windows, usage budgets, session-start retry
policy, cleanup crash recovery, signing rollout, KMS access boundaries and
backup objectives. Validate preserved fixtures before retiring any decoder.
