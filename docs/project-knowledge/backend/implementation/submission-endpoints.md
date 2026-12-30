---
title: "Submission sessions, snapshots and results"
aliases:
  - "Submission sessions, snapshots and results"
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: ["../../../../backend/app/features/respondent/services/sessions.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# Submission sessions, snapshots and results

See [survey access](survey-access-and-identity.md) for identity decisions and
[profile 1](submission-profile-v1.md) for the wire format.

## HTTP contract

| Endpoint | Authority | Result |
| --- | --- | --- |
| `POST /api/v1/respondent/submission-sessions` | Survey access token from resolution; optional Auth0 user | 201, attempt credentials |
| `PUT /api/v1/respondent/submission-sessions/current/snapshot` | Submission JWT in JSON body | 200, accepted revision; 409 if equal/older |
| `POST /api/v1/respondent/submission-sessions/current/complete` | Opaque completion credential in JSON body | 200, observed completion revision/time |
| `GET /api/v1/projects/{project_id}/surveys/{survey_id}/submissions` | Current `submission:view`, scoped to survey | Paginated session metadata |
| `GET /api/v1/projects/{project_id}/surveys/{survey_id}/submissions/{session_id}/response` | Current `submission:view`, scoped to survey | Session metadata, current revision and decrypted snapshot |
| `POST /api/v1/projects/{project_id}/surveys/{survey_id}/submissions/export` | Fresh `submission:view` for the survey | Download |
| `DELETE /api/v1/projects/{project_id}/surveys/{survey_id}/submissions/{session_id}` | Fresh `submission:view` for the survey | Erase a session and its response |

Resolve a link or public slug before starting. Resolution returns the published
document and a short-lived grant. Start checks its account binding and creates
a fresh session with separate save and completion credentials. An assigned link
is consumed on successful completion. Concurrent attempts cannot both consume
its last available completion. There is no browser recognition or resume cookie.

Snapshot example:

```json
{
  "submission_token": "the-write-jwt",
  "revision": "12",
  "answers": [
    {"type": "integer", "field_key": 15, "state": "answered", "answer_value": 5},
    {"type": "cleared", "field_key": 16, "state": "cleared"}
  ]
}
```

Each answer names its field by `field_key` and declares its answer type in
`type`, matching the field's answer spec; a cleared answer has type `cleared`.
Keys are the integers in the published document (profile 1 lists the types and
values). Omission means unanswered and removes any earlier value. `cleared`
carries no value. Unknown/duplicate fields, a type that differs from the field's,
unknown/duplicate options, extra members and values outside signed constraints
are rejected. Requiredness is never checked on save. Snapshots can be partial.
An answer cannot submit its own `answer_spec`.

Revisions are canonical positive decimal **strings**, from 1 through
9223372036854775807. The database stores BIGINT. Gaps are allowed; equal/lower
revisions change nothing. A lost save acknowledgement followed by a conflict
does not prove that the original write failed. The client retries the original
snapshot/revision, never relabels an old retry as a newer snapshot.

Completion accepts `{"completion_token": "...", "revision": "12"}`. It checks
that the current response has that revision and records the observation. Repeating
the same completion returns the same result; a different completion revision
conflicts. It does not validate requiredness, freeze answers, or revoke an
unexpired write JWT. A concurrent/later higher revision may replace the response.
Result reads always return the latest stored snapshot, not an immutable final
snapshot. Session metadata includes `completion_revision` so staff can distinguish
the completion observation from a later current revision. Permanent closure would require an additional save-side gate and a
different contract. The old per-field analytics endpoint is not part of this
snapshot protocol.

## Authority and limits

Write JWTs use Ed25519 (`alg=EdDSA`), `typ=flowform-submission+jwt`, a configured
`kid`, issuer and dedicated audience. Required
claims are `iss`, `aud`, `exp`, `jti`, `protocol_version`,
`session_public_key`, `response_locator`, `store_namespace`, `answer_definitions`.
`jti` is independent random credential identity, not a core session ID.
`answer_definitions` is the version's compiled definitions string, stored when
the version was published and bound to the submission credential at start;
see profile 1 for its encoding.
Binary claims use canonical unpadded base64url. PyJWT verifies the signature,
configured algorithm, issuer, audience and expiry. Dedicated keys and audiences
establish token purpose; header type is descriptive. Namespace selection and
typed payload conversion happen once after verification.

The issuer holds the private signing key; the snapshot service receives only
the verifier and its public keys. The initial monolith still holds all roles
in one process; this is logical separation, not process-compromise isolation.

Initial bounds: 1,000 fields/answers, 100 options per choice field and a
2 MiB start/save body. JWTs, snapshots and compiled definitions have no separate byte cap. Text and collection bounds also come
from the shared survey models. Integer answers are within JavaScript's exact
signed integer range; finite floating-point numbers use the existing number
specification, without invented decimal-step semantics. Dates use canonical
YYYY-MM-DD. Loops/repeated instances and workflow execution are not
supported by profile 1. Visibility does not revoke a field's signed write authority.

The session TTL defaults to seven days, configurable down to 60 seconds. JWT
clock skew is 30 seconds. The core `expires_at` records nominal credential expiry.
Reducing the issuance TTL does not invalidate outstanding longer-lived tokens;
verification uses each token's signed expiry. Cleanup additionally waits
for skew and a five-minute in-flight drain interval.
Save transactions are bounded by a 30-second handler timeout and PostgreSQL
statement timeout (10-second lock timeout).

## Configuration and rollout

Configure these `FLOWFORM_` settings:

- `SUBMISSION_SIGNING_PRIVATE_KEY`: Ed25519 PKCS8 PEM; absent disables issuance.
- `SUBMISSION_SIGNING_KEY_ID`: current signing key ID, default `primary`.
- `SUBMISSION_VERIFICATION_KEYS`: JSON map of key IDs to public PEMs. The issuer's
  public key is included automatically; a conflicting mapping fails startup.
- `SUBMISSION_ISSUER`, `SUBMISSION_AUDIENCE`, `SUBMISSION_LIFETIME_SECONDS`.
- `SUBMISSION_ENVIRONMENT`: a stable, distinct deployment identifier included in
  protected-material contexts; changing it breaks existing recovery.
- `SUBMISSION_STORE_NAMESPACE`: immutable logical destination for this deployment,
  default `response`. The first implementation supports this deployment's configured
  response database (`connection_reference={"bind_key":"response"}`). Other
  destinations fail closed instead of being silently redirected.
- `SUBMISSION_ENCRYPTION_KMS_KEY`, `SUBMISSION_LINKAGE_KMS_KEY`: both or neither.
  SDK credentials use the provider chain. Ciphertext rows retain returned immutable
  KMS key ARNs, so an alias change does not redirect historical decryption.

Retain old verification keys until all their credentials and skew expire. A
save-only deployment needs public keys and response write credentials, not the
issuer private key or KMS. The current app also hosts other roles; actual process
separation requires a dedicated deployment composition and IAM/database roles.

Initialize empty databases using [the generated snapshots](../../data/database-migrations.md).
The API does not apply DDL at startup.

Run retention deliberately, for example:

```bash
uv run python -m app.core.submission_cleanup --retention-days 30 --batch-size 25
```

Each batch locks eligible sessions, recovers locators, commits response deletion,
then deletes core sessions. A crash before core commit leaves sufficient protected
state to repeat deletion safely. Completed and unfinished attempts share the
explicitly chosen retention interval after credential expiry. Backups, WAL and
exports have separate retention; deleting one live row does not erase those copies.

Before production rollout, apply schema changes, configure signing/KMS/routing,
run PostgreSQL concurrent-revision and link-consumption checks, verify AWS KMS
context round trips, and exercise recovery with deployment secrets. These are
operational verification steps, not missing participant endpoints.
