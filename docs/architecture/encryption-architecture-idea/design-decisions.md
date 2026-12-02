# Design decisions and open questions

[Overview](README.md)

**Status: reconciliation of the supplied revised design, not implementation
approval or a completed cryptographic review.** Each mechanism's authoritative
details live in its linked section.

## Reading the supplied material

The user's latest explanation, the later “combined architecture” description,
and the attached “FlowForm — Encryption, Linkage and Submission Authorisation”
summary establish the revised direction. Earlier fragments describe exploratory
alternatives and are not all simultaneously applicable. This document preserves
those distinctions so future edits do not reintroduce them by accident.

## Reconciled conflicts

| Earlier or ambiguous wording | Revised interpretation | Owner |
| --- | --- | --- |
| Session private key in a response envelope | Protected session material lives in core; there is no response envelope | [Data](08-data-architecture.md) |
| Authenticated, encrypted JWT | Signed, readable session JWT and signed question segments; no token decryption | [Authorisation](06-submission-authorisation.md) |
| One JWT per question | CBOR payload inside COSE_Sign1, signed with Ed25519 | [Authorisation](06-submission-authorisation.md) |
| Session key generated from survey public key | Independently generated encryption pair; survey public key protects the private half | [Keys](03-key-hierarchy.md) |
| “Derive the addressing key” at session start | Generate a random session secret; derive locators from it | [Linkage](05-cryptographic-linkage.md) |
| “Linkage private key” | Proposed separate symmetric survey linkage key protecting symmetric session addressing secrets | [Keys](03-key-hierarchy.md) |
| No addresses possible without survey linkage key | Survey key protects recovery of `K_address`; possession of `K_address` or issued locators bypasses that recovery step | [Linkage](05-cryptographic-linkage.md) |
| “No decrypting” everywhere | No decryption during saves; issuance may recover the symmetric survey linkage key and recovery decrypts historical material | [Responsibilities](09-component-responsibilities.md) |
| Public-key encryption makes submission fast | It removes historical key retrieval; actual CPU/latency benefits require benchmarks | [Performance](12-performance.md) |
| Fixed-address overwrite is idempotent | One current row; fresh ciphertext and delayed retries require explicit ordering semantics | [Authorisation](06-submission-authorisation.md) |
| Response database write before encryption | Validate, encrypt, then persist ciphertext | [Execution](10-execution-lifecycle.md) |
| No linkage keys or secrets at all | No daily rotating global lookup key; survey protection and session addressing secrets remain | [Keys](03-key-hierarchy.md) |
| No secret material in workers | No long-lived decryption/addressing/signing secret required by the save function; database credentials and transient encryption randomness still exist | [Threat model](02-threat-model.md) |
| Independent service required | Save responsibility initially belongs to main API; enforce process isolation separately if needed | [Responsibilities](09-component-responsibilities.md) |

## Proposed defaults introduced here

Read the status labels as a progression from agreed direction to a precise,
reviewed protocol:

```mermaid
flowchart TD
    Baseline["Baseline direction<br/>Core secrets + signed capabilities<br/>Independent encrypted answer rows"] --> Defaults["Proposed defaults<br/>Key protection, crypto profile<br/>Address format and overwrite policy"]
    Defaults --> Decisions["Resolve open protocol decisions"]
    Decisions --> Evidence["Fixtures + negative cases<br/>Recovery checks + benchmarks"]
    Evidence --> Ready["Implementation-ready protocol"]
    Evidence -->|"Findings require revision"| Decisions
```

The documentation is at the baseline/defaults stage. The diagram does not imply
that protocol review or implementation evidence already exists.

These complete the explanation without claiming that earlier chats settled them:

1. An independent KMS-protected symmetric `K_link` per survey linkage version,
   using authenticated symmetric encryption to protect session addressing
   secrets. A separate asymmetric linkage pair remains an alternative.
2. A candidate HPKE profile using X25519, HKDF-SHA256, and AES-256-GCM in fresh
   single-shot base contexts. The suite is now decided (below); the library
   remains open.
3. Full-length HMAC-SHA256 locators with versioned domain-separated inputs.
4. Asymmetric session-token signing so the verifier has no forging authority;
   exact JOSE profile and signer/key separation remain open.
5. Encrypted `cleared` answer state and last committed write wins as the baseline
   overwrite policy.
6. A logical response-store namespace authenticated by the session JWT and
   resolved through preconfigured routing.
7. Response rows omit session key fingerprints and token identifiers, and
   session secrets remain stable through ordinary credential renewal.

## Decisions taken

The ORM mappings follow this proposal; these choices settle parts of the open
"physical record layout" decision below. Recorded 2 December 2026.

| Decision | Choice | Where |
| --- | --- | --- |
| Survey linkage protection | Proposed default: symmetric `K_link`, KMS-wrapped | `survey_key_versions` in [survey_key.py](../../../app/models/orm/survey_key.py) |
| Survey key versioning | One append-only `survey_key_versions` row per version, keyed `(survey_id, version)`, holding both the encryption pair and `K_link`. They rotate together; each keeps its own KMS key. Rotating one copies the other's wrapped value into the new version. `retired_at` stops new issuance, not recovery | [survey_key.py](../../../app/models/orm/survey_key.py) |
| Session recovery material | Columns on `submission_sessions`, written in the same insert (replaced the earlier one-to-one table) | [submission_session.py](../../../app/models/orm/submission_session.py) |
| Recovery material deletion order | Session FKs to surveys and projects are `RESTRICT`: delete response rows, then the session; a survey or project cascade cannot destroy recovery material first | [submission_session.py](../../../app/models/orm/submission_session.py) |
| Protocol versions | One `protocol_version` per row naming an immutable profile in code (HPKE suite, answer/validation formats, key-protection formats, addressing derivation). Never edited; any change needs a new profile, and old profiles stay supported. Profile 1 stays a draft until the remaining open items below are decided | [protocol.py](../../../app/capabilities/encryption/protocol.py) (draft), [submission_session.py](../../../app/models/orm/submission_session.py), [encrypted_answer.py](../../../app/models/orm/encrypted_answer.py) |
| Binary payloads | HPKE `enc` and the AES-GCM nonce are serialised inside their protected payloads, not separate columns; answer rows store one opaque `encrypted_payload` | [encrypted_answer.py](../../../app/models/orm/encrypted_answer.py) |
| Profile 1 suite and layouts | Base-mode HPKE with X25519 / HKDF-SHA256 / AES-256-GCM; raw 32-byte keys; answers `enc ‖ ciphertext`, session private key `enc ‖ ciphertext` (80 B), addressing secret `nonce ‖ ciphertext` (60 B), survey keys as raw KMS blobs; whole context in `info` with empty AAD; deterministic CBOR; no compression or padding | [Encryption](04-encryption-protocol.md#profile-1-decisions) |
| Response namespace | Each response store is its own namespace; `answer_locator` alone is the primary key | `encrypted_answers` in [encrypted_answer.py](../../../app/models/orm/encrypted_answer.py) |
| Response row timestamp | No `updated_at` | [encrypted_answer.py](../../../app/models/orm/encrypted_answer.py) |
| Core per-answer records | No answer-slot rows and no submission events; `last_activity_at` removed, because saving never writes to core | — |
| Old FlowForm material removed | Response envelopes, session DEKs, the global Secrets Manager linkage key and the single survey branch key | — |
| Session resumption credential | Old `browser_session_token_hash` removed; renewal credentials are still open (below) | — |

## Decisions needed before implementation

| Decision | Why it matters | Authoritative section |
| --- | --- | --- |
| Symmetric or asymmetric survey linkage protection | Determines whether issuance needs survey linkage decryption | [Keys](03-key-hierarchy.md) |
| HPKE library, key-protection context bytes, namespace representation, CBOR value semantics, size limits, test vectors | Required for interoperability and security review (suite and payload layouts are decided) | [Encryption](04-encryption-protocol.md) |
| JOSE/COSE profiles, verification-key distribution, TTL/skew/renewal | Determines write authority and rotation compatibility | [Authorisation](06-submission-authorisation.md) |
| Last-write-wins acceptance or revision protocol | Determines retry/concurrency behaviour | [Authorisation](06-submission-authorisation.md) |
| Immediate revocation and completion closure | Changes the no-session-lookup baseline or needs another gating mechanism | [Authorisation](06-submission-authorisation.md) |
| Constraint vocabulary, precision, supported answer families | Required to issue and interpret authenticated validation facts | [Validation](07-answer-validation.md) |
| Stable question UUIDs, repeated instances, definition retention | Required to find every historical answer | [Linkage](05-cryptographic-linkage.md) |
| Staged eligibility, cross-answer checks, completion authority | Requires information beyond one signed local answer capability | [Execution](10-execution-lifecycle.md) |
| Physical record layout, privileges, routing, sharding | Determines persistence correctness and runtime dependencies | [Data](08-data-architecture.md) |
| Session-start retries, deletion, backups, rotation limits | Preserves recovery across failures and lifecycle changes | [Key lifecycle](11-key-lifecycle.md) |
| Separate IAM/process roles and result-decryption permission | Determines the actual compromise boundary | [Responsibilities](09-component-responsibilities.md) |
| Token/answer limits, throughput/latency targets | Needed to assess the claimed scalability benefits | [Performance](12-performance.md) |
| Timestamp, telemetry, export, and audit retention | Determines residual metadata exposure | [Privacy](13-privacy.md) |

## Protocol completion evidence

Before describing the proposal as implementation-ready, produce an exact byte
profile with independent fixtures, library/test-vector results, negative token
and context-binding cases, concurrent-overwrite results, a restart-and-restore
recovery demonstration, a middleware-inclusive no-core-read save trace, and
benchmarks for realistic survey and answer sizes. Keep each result with the
mechanism it verifies rather than treating a checklist as proof of security.

## Standards references

These references support the primitives and verification practices. Their use
does not establish that this application-level composition has been reviewed.

- [RFC 9180: Hybrid Public Key Encryption](https://www.rfc-editor.org/rfc/rfc9180.html).
- [RFC 2104: HMAC](https://www.rfc-editor.org/rfc/rfc2104.html).
- [RFC 8725: JWT Best Current Practices](https://www.rfc-editor.org/rfc/rfc8725.html).
- [RFC 8949: CBOR](https://www.rfc-editor.org/rfc/rfc8949.html).
- [RFC 9052: COSE structures](https://www.rfc-editor.org/rfc/rfc9052.html).
- [RFC 9864: Fully specified JOSE and COSE algorithms](https://www.rfc-editor.org/rfc/rfc9864.html).
- [AWS KMS Encrypt](https://docs.aws.amazon.com/kms/latest/APIReference/API_Encrypt.html)
  and [key rotation](https://docs.aws.amazon.com/kms/latest/developerguide/rotate-keys.html).
- [Pydantic strict validation](https://docs.pydantic.dev/latest/concepts/strict_mode/).
