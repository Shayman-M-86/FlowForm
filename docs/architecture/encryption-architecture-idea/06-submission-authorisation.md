# 6. Submission authorisation

[Overview](README.md) · [Previous: linkage](05-cryptographic-linkage.md) · [Next: validation](07-answer-validation.md)

**Status: signed JWT plus CBOR/COSE question segments is baseline.** Field names,
lifetimes, and complete interoperable wire profiles remain proposed.

## Separate signing authority

Only the trusted issuer can sign submission credentials. The save endpoint
holds public verification keys. It must not possess an HMAC signing secret
shared with the issuer: that would also let it forge authority.

Submission credentials have dedicated token types, purposes, audiences, and
key policies. They are distinct from Auth0 access tokens and the repository's
existing HS256 permission tokens. Use the verification practices in
[RFC 8725](https://www.rfc-editor.org/rfc/rfc8725.html): fixed algorithm
allowlists, issuer/audience checks, explicit token types, and mutually exclusive
validation rules.

## Session JWT

Proposed signed claims:

| Claim | Meaning |
| --- | --- |
| `iss`, `aud` | Trusted issuer and specific submission-save audience |
| `iat`, `nbf`, `exp` | Issuance and bounded validity window |
| `jti` | Random credential-bundle identifier independent of the core session UUID |
| `purpose`, `protocol_version` | Submission-write purpose and supported application version |
| `session_public_key`, `hpke_profile` | Recipient encryption key and allowlisted profile |
| `store_namespace` | Logical, preconfigured response destination |

The signature header supplies an allowlisted algorithm, key identifier, and
dedicated type. The token contains no question list, addressing secret, private
key, participant identity, or core session identifier. Its size is independent
of question count within a fixed profile.

## Question segment

One session JWT is paired with whichever question segment applies to the save:

```mermaid
flowchart TD
    Issuer["Trusted issuer signs the bundle"]
    Issuer --> JWT["Session JWT<br/>jti = bundle-A<br/>Public key + expiry + destination"]
    Issuer --> Q1["Question segment 1<br/>binding = bundle-A<br/>Q1 + L1 + constraints"]
    Issuer --> Q2["Question segment 2<br/>binding = bundle-A<br/>Q2 + L2 + constraints"]
    JWT --> Request["Save Q2:<br/>JWT + segment 2 + answer"]
    Q2 --> Request
    Request --> Save["Save endpoint verifies both signatures"]
```

Each question's authorisation is a CBOR payload carried in `COSE_Sign1` and
signed with Ed25519. It is not a second JWT. The proposed payload includes:

- A dedicated purpose and protocol version.
- The session JWT's `jti` as its binding.
- The question UUID and its 32-byte locator.
- The validation profile and typed constraints defined in [validation](07-answer-validation.md).
- An expiry no later than the session JWT's expiry.

Use [CBOR](https://www.rfc-editor.org/rfc/rfc8949.html) for compact typed
representation and [COSE_Sign1](https://www.rfc-editor.org/rfc/rfc9052.html#section-4.2)
for the signed object. Security-relevant headers are protected. Verify the
original signed payload bytes before interpreting them as trusted constraints.
Bound parsing and reject duplicate map keys, unexpected tags, unsupported
critical headers, and unknown constraint forms.

Ed25519 is the supplied segment-signing choice. Prefer the fully specified
identifiers in [RFC 9864](https://www.rfc-editor.org/rfc/rfc9864.html#section-2.2)
(COSE `-19`, JOSE `Ed25519`) where the selected libraries support them. Library
compatibility, JWT signing choice, and any explicit legacy `EdDSA` profile must
be resolved before freezing the wire contract; do not dynamically accept both
based on untrusted input.

## Verification contract

```mermaid
flowchart TD
    Input["Bounded request"] --> JWTCheck{"JWT signature,<br/>purpose and time valid?"}
    JWTCheck -->|"No"| Reject["Reject before storage"]
    JWTCheck -->|"Yes"| SegmentCheck{"Question signature,<br/>purpose and time valid?"}
    SegmentCheck -->|"No"| Reject
    SegmentCheck -->|"Yes"| Bind{"Question binding<br/>equals JWT jti?"}
    Bind -->|"No: mixed session bundles"| Reject
    Bind -->|"Yes"| Profile{"Supported versions,<br/>key and destination?"}
    Profile -->|"No"| Reject
    Profile -->|"Yes"| Answer["Validate answer → encrypt → upsert"]
```

1. Apply request, token, and nesting limits before expensive work.
2. Verify the JWT with a configured trusted key; validate type, purpose,
   algorithm, issuer, audience, time claims, and supported profile.
3. Verify the question segment with an authorised question-signing key; check
   its purpose, version, expiry, and validation profile.
4. Require its session binding to equal the verified JWT's `jti`.
5. Obtain the question UUID, locator, and constraints from the verified segment.
   Reject or require equality for any duplicated request fields.
6. Resolve only the authenticated logical store namespace through local
   configuration. Validate the public key and encryption profile.
7. Validate and encrypt the answer, then write at the authenticated locator.

Never follow a request-provided key URL. Signing-key rotation is distributed
outside the save request. An unknown key identifier is rejected rather than
triggering network discovery or a database lookup.

## Expiry, renewal, and closure

These are bearer write capabilities. Possession of the matching pair permits
repeated saves until expiry. Short lifetimes bound exposure but their duration
and clock-skew allowance remain open.

A new `jti` requires reissuing the matching question segments. Renewal through
core rechecks eligibility and preserves the session public key, addressing
secret, survey version, and answer locations. Pin one encryption/validation
profile per active session unless an explicit migration protocol says otherwise.

The baseline has no immediate per-session revocation check. Marking a session
completed in core does not invalidate already issued tokens. Global key
withdrawal invalidates every token using that signing key, not one session.

## Overwrites and replay

This example shows why an address-stable retry can still restore an older value:

```mermaid
sequenceDiagram
    participant Browser
    participant Save as Save endpoint
    participant DB as Response database
    Browser->>Save: Save older value A at L1
    Save->>DB: Upsert fresh ciphertext for A
    DB-->>Save: Commit A
    Note over Browser,Save: Acknowledgement lost and retry is delayed
    Browser->>Save: Save newer value B at L1
    Save->>DB: Upsert fresh ciphertext for B
    DB-->>Save: Commit B
    Browser->>Save: Retry older value A at L1
    Save->>DB: Upsert fresh ciphertext for A again
    Note over DB: Current row now contains A
```

The baseline uses last committed write wins. A retry encrypts again and can
overwrite a newer value if it arrives later. “One row per locator” is the
guarantee; strict exactly-once effects and stale-write protection are not.

If ordering is required, select a persisted ordering/conflict protocol, for
example an atomic conditional upsert with a defined revision rule. That can
avoid a separate application read, but introduces durable concurrency state
and additional retry semantics. A client mutation UUID alone does not establish
ordering or deduplicate requests.
