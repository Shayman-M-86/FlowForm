# 3. Cryptographic key hierarchy

[Overview](README.md) · [Previous: threat model](02-threat-model.md) · [Next: encryption protocol](04-encryption-protocol.md)

**Status: baseline hierarchy; proposed symmetric linkage protection default.**
This section owns what keys exist. Rotation is owned by [key lifecycle](11-key-lifecycle.md).

## Key inventory

| Symbol | Kind and scope | Purpose | Durable location |
| --- | --- | --- | --- |
| `K_KMS` | AWS-managed symmetric wrapping root | Protect survey private and linkage material | AWS KMS; core stores key references |
| `PK_survey`, `SK_survey` | Independent encryption pair per survey key version (shared with `K_link`) | Protect/recover session private keys | Public key and KMS-wrapped private key in core |
| `K_link` | Independent random 256-bit symmetric key per survey key version | Protect/recover session addressing secrets | KMS-wrapped value in core |
| `PK_session`, `SK_session` | Independent encryption pair per session | Encrypt/decrypt answers | Public key in core and JWT; protected private key in core |
| `K_address` | Independent random 256-bit secret per session | Derive answer locators | Protected value in core |
| Issuer signing keys | Asymmetric signing keys, separate from encryption keys | Authenticate session JWTs and question segments | Trusted signing facility; verifiers receive public keys |
| HPKE ephemeral material | Fresh per encryption operation | Protect one payload | Only the public encapsulation output is retained |

Generate session keys with a cryptographic library's key-generation operation.
They are not derived from a survey public key or a participant identifier.
Generate `K_address` independently with a cryptographically secure random source.

## Protection relationships

```mermaid
flowchart TD
    KMS[AWS KMS wrapping root] -->|wraps| SKS[Survey private encryption key]
    KMS -->|wraps| KL[Survey linkage protection key]
    PS[Survey public encryption key] -->|HPKE protects| SKI[Session private encryption key]
    SKS -->|recovers| SKI
    KL -->|AEAD protects and recovers| KA[Session addressing secret]
    PI[Session public encryption key] -->|HPKE encrypts| A[Answers]
    SKI -->|decrypts| A
    KA -->|HMAC with question identity| L[Answer locators]
```

`K_link` is a symmetric secret: it has no public/private halves. The private keys
in the recovery chain belong to the encryption pairs. Descriptions of “both
linkage and encryption private keys” are therefore replaced by precise names.

This is a proposed interpretation of the supplied linkage description. A
separate survey linkage encryption pair could protect `K_address` using only its
public key during session creation. That alternative would move linkage-key
decryption entirely to recovery, but adds another asymmetric hierarchy. It is
not required by the stateless save path; it remains an explicit alternative.

## Authenticated key protection

Use different protection purposes for the survey private key, survey linkage
key, session private key, and session addressing secret. Bind each protected
value to its environment, owning survey/session, key version, and protection
format as applicable. Exact encodings belong to the encryption protocol.

Store immutable key-version references alongside protected values. A current
key alias is insufficient to recover a session after rotation.

AWS KMS symmetric `Encrypt` supports small secret blobs up to 4,096 bytes and
an encryption context. That context is visible metadata, so keep personal data
and secrets out of it. See the [AWS Encrypt API](https://docs.aws.amazon.com/kms/latest/APIReference/API_Encrypt.html).

## Material lifetime

The session public and private keys are generated as one pair. They then follow
different paths; only the protected private form is retained in core.

```mermaid
flowchart TD
    Generate["Independent session key generation"]
    Generate --> Public["Session public key"]
    Generate --> Private["Session private key<br/>Transient plaintext"]
    Public --> JWT["Signed JWT → participant → save endpoint"]
    Public --> CorePublic["Core: public key for later renewal"]
    Private --> Wrap["Protect with survey public key"]
    Wrap --> CorePrivate["Core: protected private key"]
    CorePrivate --> Recover["Authorised recovery<br/>Survey private key recovers it"]
    Recover --> Answers["Decrypt historical answers"]
```

Session creation temporarily holds the newly generated session private key and
addressing secret. Protect them before committing core and do not retain them
in a submission cache. The issuer may need KMS to recover `K_link` on a cold
path under the symmetric default; the no-decryption requirement applies to
answer saving.

Recovery temporarily holds survey and session secrets. Minimise their lifetime;
Python object deletion does not guarantee memory zeroisation. Selecting any
recovery-side key cache is a separate operational decision. No such cache is
required for saving.
