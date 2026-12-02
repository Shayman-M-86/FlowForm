# 4. Encryption protocol

[Overview](README.md) · [Previous: key hierarchy](03-key-hierarchy.md) · [Next: linkage](05-cryptographic-linkage.md)

**Status: suite, key serialisation and binary payload layouts decided for
profile 1; context values, size limits, library and test vectors still open.**
This is not yet a complete wire specification.

## Encryption profile

Use a maintained implementation of HPKE with a fresh single-shot context for
each answer and each session-private-key wrap. Profile 1 is base mode with
DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, and AES-256-GCM.

## Profile 1 decisions

Recorded 2 December 2026.

| Decision | Choice |
| --- | --- |
| HPKE mode | Base, fresh single-shot context per encryption |
| KEM / KDF / AEAD | DHKEM(X25519, HKDF-SHA256) / HKDF-SHA256 / AES-256-GCM |
| Key serialisation | Raw 32-byte X25519 keys; no DER or other wrapper |
| Authenticated context | Entire context in HPKE `info`; AAD empty |
| Structured encodings | Deterministic CBOR ([RFC 8949 §4.2](https://www.rfc-editor.org/rfc/rfc8949.html#section-4.2)) for the context and the answer plaintext |
| Payload framing | Fixed-length prefix followed by the ciphertext; no length fields, JSON or Base64 |
| Version identification | The row's `protocol_version` column; payloads do not describe themselves |
| Compression, padding | None |
| Database representation | `BYTEA` |

Binary layouts (`‖` is concatenation; every ciphertext includes its 16-byte
AEAD tag):

| Protected material | Layout | Size |
| --- | --- | --- |
| Answer (`encrypted_payload`) | `enc (32) ‖ ciphertext` | 48 + plaintext |
| Session private key | `enc (32) ‖ ciphertext (32 + 16)` | 80 bytes |
| Session addressing secret | `nonce (12) ‖ ciphertext (32 + 16)` | 60 bytes |
| KMS-wrapped survey keys | Unmodified KMS ciphertext blob | KMS-defined |

Parsing an answer is `enc = payload[:32]`, `ciphertext = payload[32:]`. The
fixed overhead is 48 bytes per answer, excluding PostgreSQL row and index
overhead. No nonce is stored for answers: HPKE derives it from the fresh
encapsulation.

[RFC 9180](https://www.rfc-editor.org/rfc/rfc9180.html) defines HPKE's KEM, KDF,
AEAD, context handling, and encapsulation output. Use its operations directly;
do not assemble a custom ECDH/encryption protocol. Let the library manage the
HPKE nonce schedule. Every overwrite uses a new encapsulation.

Base mode does not authenticate the sender. Write authority comes from
[signed capabilities](06-submission-authorisation.md); proving stored-record
provenance would require an additional mechanism. HPKE also does not provide
application replay protection or historical secrecy after recipient-key
compromise.

## Answer plaintext and stored ciphertext

```mermaid
flowchart LR
    Public["Verified session public key"] --> Seal["Fresh single-shot HPKE encryption"]
    Plain["Question UUID<br/>Answer state + value"] --> Seal
    Context["Purpose + protocol version<br/>Namespace + expected locator"] -->|"info (AAD empty)"| Seal
    Seal --> Enc["Public encapsulation output: enc"]
    Seal --> Cipher["Ciphertext + authentication tag"]
    Enc --> Row["Response row at signed locator"]
    Cipher --> Row
```

This shows the HPKE profile's inputs and durable outputs. The encapsulation
output is stored with each answer so recovery can decrypt it.

The versioned plaintext payload is deterministic CBOR containing the question
UUID, answer state (`answered` or `cleared`), and validated answer value; the
exact value semantics per answer type are still open. Include any recovery
metadata needed to interpret the answer under the pinned survey definition
inside this encrypted payload. Reject extra fields and bound payload sizes.

The response row stores a protocol version and one opaque encrypted payload.
The protocol version names an immutable profile defined in code, which fixes the
allowlisted suite, the payload format, and how the payload serialises the
encapsulation output `enc` and the ciphertext with its authentication tag
(profile 1: `enc ‖ ciphertext`, above).
These describe an encryption instance, not a response envelope grouping answers.
The exact row contract is owned by [data architecture](08-data-architecture.md).

Conceptual operation, not library API syntax:

```text
answer_context = Encode(purpose, protocol_version, store_namespace, locator)
(enc, ciphertext) = HPKE_Seal(PK_session, info=answer_context,
                              aad="", plaintext=answer_payload)
encrypted_payload = enc ‖ ciphertext
```

The whole context goes in `info`, which RFC 9180 recommends for auxiliary
authenticated information in single-shot use; AAD stays empty.

Recovery reconstructs this context from the expected location and validated
format metadata, then opens with `SK_session`. It verifies that the decrypted
question UUID matches the question used to derive the locator.

## Context encoding

`Encode` is a fixed-order deterministic CBOR array:

| Position | Value | CBOR type |
| --- | --- | --- |
| 0 | Purpose label `flowform:answer` | text string |
| 1 | `protocol_version` | unsigned integer |
| 2 | Response-store namespace | proposed text string; representation still open |
| 3 | Answer locator | 32-byte byte string |

Still open: the namespace's exact representation and length limit. Do not use
ambiguous text concatenation or ordinary JSON object serialisation as an
implicit cryptographic encoding.

Answer context includes a fixed application purpose, the protocol version
(which fixes the format and suite), logical store namespace, and locator. It excludes session IDs, JWT identifiers,
and session-public-key fingerprints from persisted cleartext metadata.

## Key-protection contexts

| Protected value | Protection | Required contextual binding |
| --- | --- | --- |
| Survey private key | KMS symmetric encryption | Environment, purpose, survey identity, immutable key version, format |
| Survey linkage key | KMS symmetric encryption | Environment, distinct purpose, survey identity, survey key version, format |
| Session private key | HPKE to `PK_survey` | Distinct purpose, environment, survey/session identity, survey key version, session public key, format |
| Session addressing secret | Proposed AES-256-GCM under `K_link` | Distinct purpose, environment, survey/session identity, survey key version, format |

The protected addressing secret is `nonce (12) ‖ ciphertext`, with a fresh
96-bit nonce; the protected session private key is `enc (32) ‖ ciphertext`
(layouts above). The exact bytes of these contexts are still open. Enforce the chosen library's limits and a per-key usage
budget before deployment; rotate protection keys before exhausting that budget.
This nonce belongs to key protection and must not be confused with HPKE's
internal answer-encryption nonce.

## Integrity and failure handling

Binding to the expected locator prevents moving one valid ciphertext to
another answer's locator:

```mermaid
flowchart TD
    Cipher["Ciphertext encrypted for locator L1"]
    Cipher --> Correct["Recover using L1 context<br/>and correct session private key"]
    Cipher --> Moved["Copy row to L2<br/>Recover using expected L2 context"]
    Correct --> Open["Authentication succeeds<br/>Check decrypted question identity"]
    Moved --> Reject["Authentication fails"]
```

Accept only configured suites and supported versions. Validate key encodings
and encapsulations through the library. Reject malformed input and failed
authentication without returning partial plaintext. Report unavailable key
services separately from invalid ciphertext to authorised operators without
exposing secret material in diagnostics.

AEAD binds a ciphertext to a location and context; it cannot detect replacement
with another valid historical ciphertext for that same context. Deletion and
rollback detection require durable evidence elsewhere if the product needs it.

## Open decisions

Choose the HPKE library, the key-protection context bytes, the namespace
representation, CBOR value semantics per answer type, size limits, and test
vectors. Assess the
classical candidate against retention and post-quantum requirements. Public-key
encryption throughput and ciphertext overhead must be measured rather than
described as inherently faster than symmetric encryption.
