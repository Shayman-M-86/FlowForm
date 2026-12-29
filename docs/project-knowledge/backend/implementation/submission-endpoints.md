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

Implemented 8 December 2026. This is the concrete API contract for the design
in `encryption-architecture-idea/`. Database changes and AWS configuration must
be applied separately; no database or AWS resources are provisioned at API startup.

## Implementation plan and outcome

The session migration and the subsequent answers/results work form one vertical
slice. The implementation follows these steps:

1. Define shared snapshot values and authenticated answer definitions. Reuse the
   authored survey specifications, but never accept a participant's specification
   as authority. Compile field definitions from the retained published document.
2. Implement profile 1 key/locator protection, snapshot encryption and recovery.
   Use the existing hybrid key representation and the library's single-shot HPKE.
3. Resolve access with one database read and sign its identity plan. Start
   applies that plan, recognition rotation, assigned-link consumption and session
   creation in one atomic SQL statement. Publishing provisions the survey keys.
4. Implement complete-snapshot saves with one conditional PostgreSQL upsert.
   Keep Auth0, permissions, core access and KMS off this execution path.
5. Implement completion as an idempotent lifecycle acknowledgement of an observed
   revision, with an independent opaque completion credential.
6. Add paginated staff session listings and separately permissioned plaintext
   retrieval. Recover one locator and one snapshot; never expose recovery material.
7. Add a retention worker which settles write authority before deleting responses,
   then removes core sessions. Preserve the session as its retry record on failure.

These steps are implemented. Verification includes signed credentials, actual
hybrid encryption/decryption, negative contexts and service/HTTP tests with fake
persistence. PostgreSQL tests also cover statement counts, rollback and racing
identity changes/link consumption. Live AWS KMS checks remain deployment checks.

## HTTP contract

All endpoints return `Cache-Control: no-store`.

| Endpoint | Authority | Result |
| --- | --- | --- |
| `POST /respondent/submission-sessions` | Survey access token from resolution; optional Auth0 user | 201, attempt credentials |
| `PUT /respondent/submission-sessions/current/snapshot` | Submission JWT in JSON body | 200, accepted revision; 409 if equal/older |
| `POST /respondent/submission-sessions/current/complete` | Opaque completion credential in JSON body | 200, observed completion revision/time |
| `GET /projects/{project_id}/surveys/{survey_id}/submissions` | Current `submission:view`, scoped to survey | Paginated session metadata |
| `GET /projects/{project_id}/surveys/{survey_id}/submissions/{session_id}/response` | Current `submission:view`, scoped to survey | Session metadata, current revision and decrypted snapshot |

Result routes ignore cached permission grants (`fresh=true`). The write JWT and
completion credential cannot retrieve answers. A missing response row returns
`snapshot: null, revision: null`; it is distinct from an empty saved snapshot.

Resolution (`POST /respondent/links/resolve` or `POST /respondent/public-surveys/resolve`)
returns `survey` (`id`, `title`), `published_version` (`version_id`, `content`) and
`access` (`token`, `expires_at`). Start accepts that token:

```json
{"access_token": "<access.token from resolution>"}
```

The response includes `status`, `started_at`, `expires_at`, `subject_code`,
`submission_token` and `completion_token`. It does not repeat the survey
document: render the one resolution returned. The access token pins that
version, so the session is for it even if publishing changed after the resolve.
It also carries what start needs from that version and the survey's active key:
the compiled answer definitions, the key version and the SHA-256 digest of its
two public keys. Resolution puts those public keys in the shared Rust public-key cache
by survey ID and key version; start takes them from there, or reads them on a miss, and
uses them only when their digest is the signed one. Start opens no secret and
makes no KMS call. A version without compiled definitions, or a survey without
an active key, is refused at resolution.
Resolution writes no database state and sets no recognition cookie. Its JWT
also carries a pregenerated subject ID when needed, the pinned response-store
ID, subject code, expected ownership, account binding/merge instructions and
browser-token rotation instructions. The browser credential itself is generated
at start and never carried in the access JWT. Start checks current version, store and subject state
inside the combined write; stale identity plans fail without partial changes.
The identity plan names its subject and code and one tagged `operation`.
`reuse` uses an existing subject whose owner must still be `expected_owner`.
`create` inserts the pregenerated subject for the caller's account, if any.
`bind` gives an unowned subject to the caller's account and may name a
`transfer_from` subject, the account's previous history. Each operation carries
the caller's `user_id`, and start refuses the token to any other caller.
An optional `anonymous_source` merges an unowned browser subject. An optional
`recognition` object rotates the browser credential and may revoke the one
presented. Merge sources must differ from the subject and from each other.
Authenticated invitations permit binding their assigned subject; other assigned
links only reuse it. Public and general access use the account or an eligible
browser subject, binding an unowned subject or creating one when needed.
Access JWTs in the previous flat format are rejected: clients must resolve again
after deploying this format. Submission credentials are unchanged.
Foreign keys enforce resource ownership, one-hop aliases preserve histories,
and statement-end uniqueness permits an atomic account transfer. Apply core
migration `0004_subject_account_transfer.py` before enabling this workflow.

| Phase | Cache hit | Cache miss |
| --- | --- | --- |
| Resolution | 1 read, 0 writes | 1 read, 0 writes |
| Start | 0 standalone reads, 1 combined write | 1 key read, 1 combined write |

These counts exclude transaction management. Public-key cache contention,
eviction or substitution falls back to the pinned key version and signed hash.
Neither phase calls KMS or an external cache service. General-access plans can
start again using their pregenerated subject; rotation issues a fresh browser
credential with each successful start. An
assigned single-use link admits only one successful start.

Start sets the recognition cookie only after its transaction commits.
The recognition cookie is Secure, HttpOnly and SameSite=Lax, scoped to
`/respondent`; its database form is a SHA-256 hash. Recognition associates a
project subject, not an old attempt. Configured CORS origins allow credentials;
cross-origin clients must opt into sending cookies to retain browser recognition.

Every start generates new independent material. No participant resume endpoint,
session cookie, credential refresh or answer restoration is provided. A consumed
single-use link cannot be retried after a lost start acknowledgement: issue a new
invitation. Nothing replaces the original recovery material.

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
the version was published and copied unchanged through the survey access token;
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

Apply the additive core schema change in [the historical submission schema](../../../development-workspace/research/submission-session-schema.sql) only
after reviewing the destination schema. It refuses pre-existing sessions because
new completion credentials cannot be fabricated or backfilled from old hashes.
For new databases, generate the independent core/response Alembic baselines from
the current ORM using the existing repository workflow. No migration or resource
creation runs at startup. The response table retains its current four-column shape.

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
