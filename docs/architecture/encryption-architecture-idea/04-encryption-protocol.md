# 4. Encryption protocol

[Overview](README.md) · [Previous: key hierarchy](03-key-hierarchy.md) · [Next: linkage](05-cryptographic-linkage.md)

**Status: HPKE baseline; suite and byte formats are proposed defaults pending
library review, test vectors, and benchmarking.** This is not a complete wire
specification.

## Candidate encryption profile

Use a maintained implementation of HPKE with a fresh single-shot context for
each answer and each session-private-key wrap. The candidate profile is base
mode with DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, and AES-256-GCM.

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
    Context["Purpose + format + suite<br/>Namespace + expected locator"] -->|"info and AAD"| Seal
    Seal --> Enc["Public encapsulation output: enc"]
    Seal --> Cipher["Ciphertext + authentication tag"]
    Enc --> Row["Response row at signed locator"]
    Cipher --> Row
```

This shows the candidate HPKE profile's inputs and durable outputs. The
encapsulation output is stored with each answer so recovery can decrypt it.

The versioned plaintext payload contains the question UUID, answer state
(`answered` or `cleared`), and validated answer value. Include any recovery
metadata needed to interpret the answer under the pinned survey definition
inside this encrypted payload. Reject extra fields and bound payload sizes.

The response row stores the format version, allowlisted suite identifier,
encapsulation output `enc`, and ciphertext including its authentication tag.
These describe an encryption instance, not a response envelope grouping answers.
The exact row contract is owned by [data architecture](08-data-architecture.md).

Conceptual operation, not library API syntax:

```text
answer_context = Encode(purpose, format_version, suite, store_namespace, locator)
(enc, ciphertext) = HPKE_Seal(PK_session, info=answer_context,
                              aad=answer_context, plaintext=answer_payload)
```

Recovery reconstructs this context from the expected location and validated
format metadata, then opens with `SK_session`. It verifies that the decrypted
question UUID matches the question used to derive the locator.

## Context encoding

`Encode` is a versioned, deterministic, typed encoding. A candidate uses a
fixed-order CBOR array with byte strings for UUIDs and locators. Specify labels,
integer widths/ranges, text encoding, and length limits before implementation.
Do not use ambiguous text concatenation or ordinary JSON object serialisation
as an implicit cryptographic encoding.

Answer context includes a fixed application purpose, format version, suite,
logical store namespace, and locator. It excludes session IDs, JWT identifiers,
and session-public-key fingerprints from persisted cleartext metadata.

## Key-protection contexts

| Protected value | Protection | Required contextual binding |
| --- | --- | --- |
| Survey private key | KMS symmetric encryption | Environment, purpose, survey identity, immutable key version, format |
| Survey linkage key | KMS symmetric encryption | Environment, distinct purpose, survey identity, linkage version, format |
| Session private key | HPKE to `PK_survey` | Distinct purpose, environment, survey/session identity, survey key version, session public key, format |
| Session addressing secret | Proposed AES-256-GCM under `K_link` | Distinct purpose, environment, survey/session identity, linkage version, format |

The addressing-secret protection stores a fresh 96-bit nonce, ciphertext, tag,
and protection version. Enforce the chosen library's limits and a per-key usage
budget before deployment; rotate protection keys before exhausting that budget.
This nonce belongs to key protection and must not be confused with HPKE's
internal answer-encryption nonce.

## Integrity and failure handling

Binding to the expected locator prevents moving one valid ciphertext into
another answer slot:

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

Choose the library, final profile identifiers, key serialisation, exact context
bytes, payload representation, size limits, and test vectors. Assess the
classical candidate against retention and post-quantum requirements. Public-key
encryption throughput and ciphertext overhead must be measured rather than
described as inherently faster than symmetric encryption.
