# 10. Execution lifecycle

[Overview](README.md) · [Previous: responsibilities](09-component-responsibilities.md) · [Next: key lifecycle](11-key-lifecycle.md)

**Status: proposed sequencing.** This section integrates the mechanisms; their
formats and security rules remain in their owning sections.

## Survey creation and publication

Create independent survey encryption and linkage protection material using the
[key hierarchy](03-key-hierarchy.md). Protect secret values before persisting
them in core. Public/private key association and project ownership are part of
that transaction's validation.

Publishing retains an immutable survey definition with unique question UUIDs
and supported validation facts. A new publication must not mutate the definition
used by existing sessions. Decide during implementation whether survey key
generation is eager at creation or lazy before the first eligible session;
the baseline requires the material to exist before issuance.

## Session creation

```mermaid
sequenceDiagram
    participant Browser as Participant
    participant Core as Core issuer
    participant DB as Core database
    participant KMS as AWS KMS
    Browser->>Core: Start session with applicable entry credentials
    Core->>DB: Resolve access, subject, pinned version and survey material
    DB-->>Core: Definition, public key and protected linkage key
    opt Survey linkage key needs recovery
        Core->>KMS: Unwrap survey linkage key
        KMS-->>Core: Survey linkage key
    end
    Note over Core: Generate independent session key pair and addressing secret
    Note over Core: Protect secrets, derive locators, prepare signed bundle
    Core->>DB: Atomically commit session, recovery material and link consumption
    DB-->>Core: Commit succeeds
    Core-->>Browser: Session JWT and signed question segments
    Note over Core: Release transient session secrets
```

The response database is absent from session creation. If the core commit
fails, the issuer does not return usable credentials.

1. Resolve survey/link access and any subject relationship using core state.
2. Pin the survey version and locally resolvable response-store namespace.
3. Generate the session encryption pair and random addressing secret.
4. Protect the private key with the survey public key and protect the addressing
   secret through the survey linkage key.
5. Derive each supported question's locator and compile its validation facts
   under [linkage](05-cryptographic-linkage.md) and [validation](07-answer-validation.md).
6. Generate an independent bundle `jti` and prepare the signed JWT and segments
   under [authorisation](06-submission-authorisation.md).
7. Commit the core session, protected material, pinned references, and any
   single-use-link consumption atomically. Return credentials only after commit.
8. Release transient private material; return no protected secret blobs to the
   participant. Do not create any row in the response database.

Preparing tokens before commit is permissible only if they remain internal
until commit succeeds. Failed issuance must not return a partial usable bundle.
An idempotency policy for session-start retries is open: losing the HTTP response
after a successful commit must not silently consume another single-use link or
replace the original recovery material.

## Answer saving

```mermaid
sequenceDiagram
    participant Browser as Participant
    participant Save as Main API save endpoint
    participant DB as Response database
    Browser->>Save: Session JWT + question segment + answer
    Note over Save: Verify signatures, expiry, purpose and session binding
    Note over Save: Validate the answer against signed constraints
    Note over Save: Encrypt with verified session public key
    Save->>DB: Upsert enc and ciphertext at signed locator
    DB-->>Save: Commit succeeds
    Save-->>Browser: Saved acknowledgement
```

All request-specific authority comes from the verified tokens. The sequence
uses no core read or private-key recovery.

The participant sends the session JWT, one question segment, answer state, and
answer value. The endpoint applies the verification and validation contracts,
then encrypts using the verified session public key and upserts at the verified
locator in the verified namespace. Acknowledge success only after commit.

No core session lookup, survey fetch, locator derivation, private-key unwrap, or
response-side envelope creation occurs. Additional answer-save analytics are
not a required synchronous core write in this baseline.

| Failure | Result |
| --- | --- |
| Malformed/expired/mismatched credential | Reject before storage |
| Answer violates authenticated constraints | Reject before storage |
| Encryption fails | No answer write |
| Response transaction fails | No success acknowledgement; participant may retry |
| Response commits but acknowledgement is lost | Retry targets the same locator; conflict semantics still apply |

## Completion and renewal

The baseline keeps core lifecycle state and already issued write authority on
separate timelines:

```mermaid
sequenceDiagram
    participant Browser as Participant
    participant Core as Core lifecycle operation
    participant Save as Save endpoint
    Browser->>Core: Complete session under dedicated completion policy
    Note over Core: Mark completed and refuse future renewal
    Core-->>Browser: Completion recorded
    Browser->>Save: Save using an unexpired existing credential pair
    Note over Save: Existing tokens still authorise writes in baseline
    Save-->>Browser: Accept if verification, validation and storage succeed
    Note over Browser,Save: After token expiry, the same pair is rejected
```

Completion is a separate stateful core operation. It authenticates the caller
under a dedicated policy, records lifecycle state, and performs any completeness
checks the product requires. Its exact credential and validation policy remain
open; possession of an answer-write segment alone is insufficient authority for
arbitrary lifecycle operations.

Core can refuse renewal after completion. Previously issued save credentials
remain valid until expiry under the baseline. Immediate closure requires an
additional revocation or write-gating mechanism. Completion must also specify
how it handles saves concurrently committing or arriving after completion.

## Authorised bulk recovery

```mermaid
sequenceDiagram
    participant Owner as Survey owner
    participant Recovery as Authorised recovery
    participant Core as Core database
    participant KMS as AWS KMS
    participant Response as Response database
    Owner->>Recovery: Request permitted plaintext results
    Note over Recovery: Enforce current result access
    Recovery->>Core: Read sessions, pinned definitions and protected keys
    Core-->>Recovery: Recovery records and immutable versions
    Recovery->>KMS: Unwrap required survey secrets by version
    KMS-->>Recovery: Survey private keys and linkage keys
    loop Each session in bounded batches
        Note over Recovery: Recover session private key and addressing secret
        Note over Recovery: Derive locators from pinned question UUIDs
        Recovery->>Response: Batch read expected locators
        Response-->>Recovery: Ciphertexts and missing locations
        Note over Recovery: Decrypt and validate question identities
    end
    Recovery-->>Owner: Permitted results or streamed export
    Note over Recovery: Release secret material and record redacted audit event
```

1. Authorise the operator for the requested project's survey results and the
   requested plaintext operation.
2. Read sessions, pinned definitions, store namespaces, and immutable protection
   versions from core, grouped for efficient processing.
3. Recover the necessary survey private encryption keys and survey linkage keys
   through KMS, once per required version within the recovery operation.
4. Recover each session's private key and addressing secret using the recorded
   authenticated contexts.
5. Enumerate that session's pinned question UUIDs and derive its locator set.
6. Fetch current encrypted rows in bounded batches per store namespace.
7. Decrypt and validate payload identities/versions, distinguish missing and
   cleared values, and produce the requested result or export.
8. Release transient secret material and record a redacted recovery audit event.

For example, one session's two question UUIDs produce locators `L1` and `L2`.
Core retains the session secret and definition; response retains independent
rows at `L1` and `L2`. Recovery recomputes the pair. Another session produces
different locators for those same questions because its addressing secret is
independent.

## Deletion

Stop renewal and settle how outstanding capabilities will expire or be rejected.
Retain recovery material while deriving and deleting the locator set, retry
partial store failures safely, and remove core recovery material only after the
required deletion work is complete. The full retention and recovery contract is
owned by [key lifecycle](11-key-lifecycle.md).
