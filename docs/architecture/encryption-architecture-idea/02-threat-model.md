# 2. Threat model and trust boundaries

[Overview](README.md) · [Previous: objectives](01-objectives.md) · [Next: key hierarchy](03-key-hierarchy.md)

**Status: proposed.** Cryptographic isolation depends on actual process, IAM,
database-role, and telemetry boundaries.

## Roles and trust

| Role | Trusted responsibility | Sensitive access |
| --- | --- | --- |
| Participant/browser | Supplies answers and holds bearer authorisations | Its tokens, public encryption key, question metadata, and plaintext answers |
| Core issuer | Checks entry eligibility, pins the definition, generates session material, signs capabilities | Core records, signing authority, transient new private material, survey linkage protection key |
| Save endpoint | Enforces authenticated constraints and writes fresh ciphertext | Plaintext answer while processing; response write access; public keys |
| Recovery operation | Checks result access and reconstructs/decrypts answers | Core records, response reads, KMS unwrap authority, recovered secrets |
| Response database | Stores current ciphertext by locator | Locators, ciphertexts, format metadata, and optional operational metadata |

The participant and network inputs are untrusted. TLS protects transport. Token
signatures protect authority carried through the browser. The issuer must be
trusted to select the correct public key, locator, constraints, and permissions.

## Compromise scenarios

This diagram shows logical trust boundaries. Enforcing them against process
compromise requires separate deployment identities where described below.

```mermaid
flowchart TD
    Browser["Participant / untrusted browser"]
    subgraph API["Main API initially: one process trust boundary"]
        Issuer["Issuer<br/>Core reads + signing authority"]
        Save["Save endpoint<br/>Sees the incoming plaintext"]
        Recovery["Recovery<br/>Authorised historical plaintext"]
    end
    Core[("Core database")]
    Response[("Response database")]
    KMS["AWS KMS"]
    Browser -->|"Start request"| Issuer
    Issuer -->|"Signed capabilities"| Browser
    Browser -->|"Capabilities + answer"| Save
    Issuer <-->|"Sessions and protected secrets"| Core
    KMS -->|"Linkage key unwrap when needed"| Issuer
    Save -->|"Ciphertext upsert"| Response
    Core -->|"Recovery material"| Recovery
    Response -->|"Ciphertext reads"| Recovery
    KMS -->|"Survey secret unwraps"| Recovery
```

**Response database disclosure:** the attacker obtains encrypted answers and
observable storage metadata. Confidentiality depends on uncompromised recipient
private keys and the selected encryption scheme. Deletion, replacement, access
patterns, and ciphertext lengths remain possible concerns.

**Core database disclosure without KMS access:** identities, survey definitions,
sessions, and protected secrets are exposed. The wrapping layers are intended
to prevent direct recovery of answer locations and private keys. Previously
captured capabilities can independently reveal locations.

**Save process compromise:** the attacker can observe incoming plaintext and
tokens and misuse its database write authority. It should have no historical
decryption keys. It can still corrupt stored answers or generate fresh
ciphertexts using observed public keys. Capability signatures constrain an
honest verifier; they do not constrain an attacker bypassing that verifier
with stolen database credentials.

**Issuer/signing-key compromise:** the attacker can mint write capabilities and
substitute encryption keys for future sessions. Separating the recovery role
reduces historical decryption exposure, but core control is security-critical.

**Recovery-role or survey-private-key compromise:** historical answers within
the accessible key hierarchy can be decrypted. A shared KMS root can widen the
scope according to its policies; independent survey keys alone do not guarantee
independent IAM access.

## Security limits

The save endpoint sees plaintext during submission. This is server-side
encryption with historical key separation. A monolith containing issuance,
saving, and recovery shares one process trust boundary even if its functions
have different interfaces.

The proposed encryption provides confidentiality and authenticated context;
it does not by itself prove who wrote a database row or establish that the row
is the newest accepted value. Replay and rollback semantics are owned by
[authorisation](06-submission-authorisation.md).

The classical candidate suite does not provide post-quantum confidentiality or
forward secrecy after recipient private-key compromise. These are accepted
limits of the candidate, subject to the [protocol decision](04-encryption-protocol.md).

## Open decisions

Determine whether production requires separate issuance and recovery processes,
how narrowly survey-specific KMS authority must be scoped, and whether durable
evidence of accepted writes is required. See [privacy](13-privacy.md) for
correlation exposure and [responsibilities](09-component-responsibilities.md)
for the proposed access matrix.
