---
title: "4. Encryption protocol"
aliases: ["4. Encryption protocol"]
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

# 4. Encryption protocol

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: key hierarchy](03-key-hierarchy.md) · [Next: linkage](05-cryptographic-linkage.md)

**Status: implemented profile frozen 8 December 2026.**

[Profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) defines the exact implemented contexts,
representation and validation contract. It supersedes draft/open wording below.

## Hybrid profile

Use a maintained HPKE implementation with a fresh single-shot base context for
every complete snapshot and every session-private-key wrap. The preferred KEM
is X-Wing: ML-KEM-768 combined with X25519 using the specified combiner.
Pure ML-KEM or classical-only X25519 does not meet this design choice.

The proposed concrete suite is X-Wing / HKDF-SHA256 / AES-256-GCM. Confirm and
freeze its precise draft revision, identifiers and library behaviour before
durable use. HPKE's name by itself only describes its KEM/KDF/AEAD construction;
not every HPKE suite is post-quantum/traditional hybrid.

Use the same hybrid protection direction for:

- Snapshot encryption to `PK_session`.
- Encryption of the complete session private material to `PK_survey`.

Survey secrets remain KMS-protected and locators use symmetric linkage
protection. These are distinct from the two asymmetric encryption layers.

[RFC 9180](https://www.rfc-editor.org/rfc/rfc9180.html) specifies HPKE.
The [PQ HPKE extension](https://datatracker.ietf.org/doc/draft-ietf-hpke-pq/)
and [X-Wing specification](https://datatracker.ietf.org/doc/draft-connolly-cfrg-xwing-kem/)
are active drafts as checked on 3 December 2026.
[cryptography's HPKE API](https://cryptography.io/en/50.0.2/hazmat/primitives/hpke/)
supports the preferred hybrid construction; select a compatible pinned version
rather than assembling a custom KEM or nonce schedule.

## Encoding and framing

Retain deterministic CBOR for the snapshot plaintext and authenticated context,
binary database payloads, no compression and no padding as proposed defaults.
The JWT separately uses its JOSE transport encoding.

| Material | Proposed payload layout |
| --- | --- |
| Submission snapshot | `enc ‖ ciphertext`, including the AEAD tag |
| Session hybrid private material | `enc ‖ ciphertext`, including both private components in the protected plaintext |
| Response locator sealed to `PK_link` | `enc ‖ ciphertext (32 + 16)`, 1,168 bytes |
| KMS-protected survey secrets | Unmodified KMS ciphertext blobs; secret representation must be specified |

For X-Wing, `enc` is 1,120 bytes; AES-GCM adds a 16-byte tag. Snapshot
overhead is therefore 1,136 bytes before plaintext framing and database costs.
No separate snapshot nonce is stored: HPKE derives its internal nonce from the
fresh encapsulation. Every overwrite has new encapsulation and derived key
material, even when the answer values happen to match.

**Key representation (decided 3 December 2026).** Survey and session keys use
a FlowForm-specific serialisation, not the standard X-Wing private key encoding:

| Key | Layout | Size |
| --- | --- | --- |
| Private | ML-KEM-768 seed `d ‖ z` (64) ‖ X25519 private scalar (32) | 96 bytes |
| Public | ML-KEM-768 encapsulation key (1,184) ‖ X25519 public key (32), X-Wing's component order | 1,216 bytes |

Standard X-Wing derives both components from one 32-byte seed. The selected
library builds the hybrid key from two separately generated component keys,
so storing both seeds avoids custom key-expansion code at a cost of 64 bytes
per key. A protected session private key is therefore 1,120 + 96 + 16 =
1,232 bytes. Do not treat these bytes as interchangeable with other X-Wing
private-key formats. Implemented in
[keys.py](../../../../backend/app/capabilities/encryption/keys.py) with a stored
recovery fixture.

A row's `protocol_version` selects an immutable profile fixing the suite,
key representations, plaintext, framing, contexts and validation rules. The
payload does not select algorithms dynamically from untrusted metadata.
Published durable profiles cannot be edited; a changed profile gets a new
version. The existing draft profile number in code is not yet a durable promise.

## Snapshot plaintext

The encrypted plaintext contains the complete current answer set: stable
question/instance identities, answer states and validated values. This is a
replacement snapshot, not a patch. No missing value is recovered from a prior
ciphertext. Exact state and omission rules are owned by
[validation](07-answer-validation.md).

Question UUIDs and values are not separate cleartext columns. Include any
interpretation metadata required by the pinned definition inside ciphertext.
Reject unsupported fields, duplicate identities and oversized payloads.

## Authenticated context

Proposed fixed-order deterministic CBOR array:

| Position | Value | Type |
| --- | --- | --- |
| 0 | Purpose `flowform:submission-snapshot` | Text |
| 1 | Protocol version | Unsigned integer |
| 2 | Logical response-store namespace | Representation and size limit to be frozen |
| 3 | Response locator | 32-byte byte string |
| 4 | Incoming snapshot revision | Positive integer within the storage range |

Put the complete context in HPKE `info`; AAD is empty for the single-shot API.
Revision is a clear database column so SQL can compare it. Its inclusion in
the authenticated context also binds the encrypted content to that revision.
A revision stored only inside ciphertext cannot support this save contract.

```text
context = Encode(purpose, protocol_version, namespace, locator, revision)
encrypted_payload = HPKE_Seal(PK_session, info=context, aad="", plaintext=snapshot)
```

Recovery constructs the expected context using the protected core locator and
namespace, the session's pinned protocol and the stored revision. Reject a row
whose protocol does not match its session. Changing the locator, namespace,
protocol or revision must fail authentication. Do not persist the core session
ID, JWT identifier or public-key fingerprint as response metadata.

## Key-protection contexts

| Protected material | Protection | Contextual binding |
| --- | --- | --- |
| Survey hybrid private material | KMS symmetric encryption | Environment, purpose, survey, immutable key version and format |
| Survey linkage private material | KMS symmetric encryption | Environment, distinct purpose, survey, immutable key version and format |
| Session hybrid private material | Hybrid HPKE to `PK_survey` | Distinct purpose, environment, survey/session, survey key version, session public key and format |
| Response locator | Hybrid HPKE to `PK_link` | Distinct locator-protection purpose, environment, survey/session, survey key version and format |

Locator protection uses a fresh encapsulation per session, like every HPKE
seal, so it needs no nonce budget. Bind the protected-locator purpose
explicitly; it is not an HMAC addressing-secret payload.
Keep secrets and personal information out of visible KMS contexts.

## Integrity and failure handling

Accept only supported profiles and library-validated keys/encapsulations.
Reject malformed inputs and failed authentication without partial plaintext.
Key-service unavailability is distinguishable to authorised operators from
invalid ciphertext without logging secrets.

HPKE base mode does not authenticate the sender. Write authority comes from
the JWT. An attacker with public keys and direct database write access can
produce fresh ciphertext. AEAD does not prove that a row is the newest: rolling
back ciphertext and revision together requires independent evidence to detect.
See [authorisation](06-submission-authorisation.md) for honest concurrency and
retry rules.

## Before implementation

Freeze the hybrid profile/draft identifiers, library version, context bytes, namespace encoding, CBOR value semantics,
bounds and independent test vectors. Signing and transport policies are
separate: hybrid encryption does not imply hybrid JWT signatures or TLS.
