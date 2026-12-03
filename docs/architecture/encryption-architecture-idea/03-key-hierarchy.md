# 3. Cryptographic key hierarchy

[Overview](README.md) · [Previous: threat model](02-threat-model.md) · [Next: encryption protocol](04-encryption-protocol.md)

**Status: hybrid hierarchy agreed; X-Wing preferred; exact wire profile open.**

## Key inventory

| Material | Scope and purpose | Durable location |
| --- | --- | --- |
| KMS wrapping roots | Symmetric protection of survey encryption/linkage secrets | AWS KMS; immutable references in core |
| `PK_survey`, `SK_survey` | Independent hybrid encryption key pair per survey key version; protects session private keys | Public key and KMS-protected private material in core |
| `K_link` | Independent random 256-bit symmetric survey linkage key; protects response locators | KMS-protected in core |
| `PK_session`, `SK_session` | Independent hybrid key pair per submission session; encrypts snapshots | Public key in core/JWT; survey-public-key-protected private material in core |
| Issuer signing keys | Authenticate the single submission JWT | Trusted signing facility; save roles hold public verification keys |
| HPKE ephemeral material | Fresh encapsulation and derived symmetric encryption material for each snapshot or private-key wrap | Only public encapsulation and ciphertext retained |

A hybrid key pair includes both the post-quantum and traditional components.
X-Wing combines ML-KEM-768 with X25519. Generate both through the selected
library's supported operations; use its defined combiner rather than
inventing an application-level combination.

The survey and session pairs are independently generated. Session keys are not
derived from survey public keys, participant identity or response locators.
Use the hybrid construction at both asymmetric layers.

## Protection relationships

```mermaid
flowchart TD
    KMS["AWS KMS symmetric wrapping"] --> SurveySecret["Survey hybrid private key material"]
    KMS --> Link["Survey linkage key K_link"]
    SurveyPublic["Survey hybrid public key"] -->|"Hybrid HPKE protects"| SessionSecret["Session hybrid private key material"]
    Link -->|"AES-256-GCM protects"| Locator["Random 32-byte response locator"]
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
pair and independent linkage key, with separate KMS references. They can rotate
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

The symmetric linkage design can require a cold KMS unwrap of `K_link` during
issuance. This is compatible with the no-decryption rule for saving.

Recovery temporarily holds survey and session secrets. Minimise their lifetime;
Python object deletion does not guarantee zeroisation. Cleanup needs the
linkage key and locator, not the session decryption key. No symmetric answer
encryption secret or private encryption key is distributed to participants.
