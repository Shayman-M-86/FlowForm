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
