---
title: "3. Cryptographic key hierarchy"
aliases: ["3. Cryptographic key hierarchy"]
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

# 3. Cryptographic key hierarchy

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: threat model](02-threat-model.md) · [Next: encryption protocol](04-encryption-protocol.md)

**Status: hybrid hierarchy agreed; X-Wing preferred; exact wire profile open.**

## Key inventory

| Material | Scope and purpose | Durable location |
| --- | --- | --- |
| KMS wrapping roots | Symmetric protection of the survey encryption and linkage private keys | AWS KMS; immutable references in core |
| `PK_survey`, `SK_survey` | Independent hybrid encryption key pair per survey key version; protects session private keys | Public key and KMS-protected private material in core |
| `PK_link`, `SK_link` | Independent hybrid linkage key pair per survey key version; protects response locators | Public key and KMS-protected private material in core |
| `PK_session`, `SK_session` | Independent hybrid key pair per submission session; encrypts snapshots | Public key in core/JWT; survey-public-key-protected private material in core |
| Issuer signing keys | Authenticate the single submission JWT | Trusted signing facility; save roles hold public verification keys |
| HPKE ephemeral material | Fresh encapsulation and derived symmetric encryption material for each snapshot or private-key wrap | Only public encapsulation and ciphertext retained |

A hybrid key pair includes both the post-quantum and traditional components.
X-Wing combines ML-KEM-768 with X25519. Generate both through the selected
library's supported operations; use its defined combiner rather than
inventing an application-level combination.

The survey encryption, survey linkage and session pairs are independently
generated. Session keys are not derived from survey public keys, participant
identity or response locators. Use the hybrid construction at every asymmetric
layer.

Linkage was symmetric (`K_link`, AES-256-GCM) until 12 December 2026. With one
protected locator per session rather than per answer, the larger hybrid
ciphertext (1,168 rather than 60 bytes per session) buys two things: session
start needs only public keys, so it makes no KMS call and holds no persistent
secret, and the right to protect a locator is separated from the right to open
one. Linkage also gets the same post-quantum protection as the answers.

## Protection relationships

```mermaid
flowchart TD
    KMS["AWS KMS symmetric wrapping"] --> SurveySecret["Survey hybrid private key material"]
    KMS --> LinkSecret["Survey linkage private key SK_link"]
    SurveyPublic["Survey hybrid public key"] -->|"Hybrid HPKE protects"| SessionSecret["Session hybrid private key material"]
    LinkPublic["Survey linkage public key PK_link"] -->|"Hybrid HPKE protects"| Locator["Random 32-byte response locator"]
    LinkSecret -->|"Authorised recovery, cleanup"| Locator
    SessionPublic["Session hybrid public key"] -->|"Fresh hybrid HPKE each save"| Snapshot["Complete answer snapshot"]
    SurveySecret -->|"Authorised recovery"| SessionSecret
    SessionSecret -->|"Decrypt"| Snapshot
```

The response locator is random addressing material, not an encryption key.
There is no per-session HMAC addressing secret and no question-locator
derivation. Its protected form replaces the earlier protected `K_address`.

## Context and versions

Bind each protected value to its environment, purpose, owner, immutable key
version and protection format. Session-private-key protection also binds the
session public key. Exact encodings belong to [protocol](04-encryption-protocol.md).

Keep survey key versions append-only. Each version holds the survey hybrid
encryption pair and the independent hybrid linkage pair, with separate KMS
references. They can rotate
under one version record without reusing the same secret for both purposes.
A current alias alone is insufficient for historical recovery.

Select and freeze a complete private-key representation for both hybrid
components. Do not retain the old assumptions of raw 32-byte public/private
encryption keys or 80-byte protected session keys. Seed-based representations
and expanded private keys are different formats and need explicit versions.

## Material lifetime

Issuance temporarily holds newly generated session private material and the
new locator. Protect them before committing core; release transient secrets
after issuance rather than maintaining a save-side session cache.

Issuance uses only the two survey public keys. Resolution caches them in the
shared Rust cache by survey ID and key version, and signs their integrity
fingerprint into the survey access token. Rust checks the fingerprint on a hit;
start reads the pinned database row on a miss. No KMS call, private key or
server-side secret cache is involved.

Recovery temporarily holds survey and session secrets. Minimise their lifetime;
Python object deletion does not guarantee zeroisation. Cleanup needs
`SK_link` and the locator, not the session decryption key. No symmetric answer
encryption secret or private encryption key is distributed to participants.
