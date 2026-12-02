# 8. Data architecture

[Overview](README.md) · [Previous: validation](07-answer-validation.md) · [Next: responsibilities](09-component-responsibilities.md)

**Status: logical proposed records.** ORM mappings now implement them in
[survey_key.py](../../../app/models/orm/survey_key.py),
[submission_session.py](../../../app/models/orm/submission_session.py) and
[encrypted_answer.py](../../../app/models/orm/encrypted_answer.py); see the
[decisions taken](design-decisions.md#decisions-taken). This section owns
persistence and relationships; field names may change.

## Core relationships

```mermaid
erDiagram
    PROJECT ||--o{ SURVEY : owns
    SURVEY ||--o{ SURVEY_VERSION : versions
    SURVEY ||--o{ SURVEY_ENCRYPTION_KEY_VERSION : protects
    SURVEY ||--o{ SURVEY_LINKAGE_KEY_VERSION : protects
    SURVEY ||--o{ SUBMISSION_SESSION : collects
    SURVEY_VERSION ||--o{ SUBMISSION_SESSION : pins
    SURVEY_ENCRYPTION_KEY_VERSION ||--o{ SUBMISSION_SESSION : wraps_private_key
    SURVEY_LINKAGE_KEY_VERSION ||--o{ SUBMISSION_SESSION : wraps_addressing_secret
    PROJECT_SUBJECT o|--o{ SUBMISSION_SESSION : associates
```

Question UUIDs belong to the retained survey version's definition. In this
repository that definition currently uses `SurveyVersion.content` JSON. This
proposal does not require a new relational question table; it requires stable,
unique question identities within the immutable session snapshot.

Existing user, participant, link, and project membership relationships remain
core concerns. Respondent identity resolution happens before token issuance.
The save endpoint receives none of those relational identifiers.

## Proposed core records

| Logical record | Persisted facts |
| --- | --- |
| Survey encryption key version | Survey/project ownership, immutable key version, public key, KMS-wrapped private key, KMS key reference, protection/context versions, creation and retirement metadata |
| Survey linkage key version | Survey/project ownership, independent linkage version, KMS-wrapped `K_link`, KMS reference and protection/context versions |
| Submission session | Internal session UUID, project/survey/version references, optional subject/link relationships, lifecycle timestamps/status, logical response-store namespace |
| Session recovery material | Session public key, protected session private key and HPKE encapsulation, survey encryption key-version reference, protected `K_address` and nonce, survey linkage key-version reference, encryption/addressing/validation format versions |
| Credential issuance metadata | Issuance/expiry information and bundle identifier if needed for renewal or audit; retention policy remains open |

Session recovery material may be columns on the session or a one-to-one core
record. That physical choice is open. Commit it with the session in one core
transaction before exposing usable credentials. Composite foreign keys should
enforce same-project, same-survey, and correct version ownership where applicable.

Core does not need plaintext answer values or a persisted per-session list of
locators. It also does not need an answer-slot row created on each save for the
baseline one-question/one-slot model. Metadata-only question activity, if later
required, needs an explicit collection design outside this write path.

## Proposed response record

The boxes below are logical record shapes, not final SQL table definitions.
Core retains recovery relationships; response rows carry their own encryption
metadata without a session-grouping column.

```mermaid
flowchart LR
    subgraph Core["Core database"]
        Session["Session<br/>Internal UUID + survey version<br/>Response-store namespace"]
        Material["Recovery material<br/>Public key + protected private key<br/>Protected addressing secret<br/>Immutable key / format versions"]
        Session --- Material
    end
    Material --> Recover["Authorised recovery<br/>Derives locators"]
    Recover -->|"Lookup L1"| R1
    Recover -->|"Lookup L2"| R2
    subgraph Response["Response database"]
        R1["Row L1<br/>Format + HPKE profile<br/>enc + ciphertext"]
        R2["Row L2<br/>Format + HPKE profile<br/>enc + ciphertext"]
    end
```

One current encrypted answer row:

| Field | Purpose |
| --- | --- |
| `answer_locator` | Full 32-byte HMAC output; primary key within the logical store namespace |
| `ciphertext_format_version` | Selects the bounded row/payload format |
| `hpke_profile` | Allowlisted encryption suite/profile |
| `enc` | HPKE encapsulation output |
| `ciphertext` | Encrypted answer payload and AEAD tag |
| Optional `updated_at` | Operational timestamp; privacy cost must be accepted |

If multiple logical namespaces share a physical table, the primary key is
`(store_namespace, answer_locator)` and the namespace is shared infrastructure
metadata. It must not encode a session or be created per session. A dedicated
table/database per namespace can use `answer_locator` alone.

There is no envelope table, envelope foreign key, session identifier, survey
identifier, question UUID, recipient public key, JWT `jti`, or session-key
fingerprint in the response row. Persisting the tokens or a shared session
fingerprint here would reintroduce explicit grouping. The question UUID and
answer state/value are inside ciphertext.

## Reads and writes

Each expected locator resolves to one of three useful result states:

```mermaid
flowchart TD
    Lookup["Lookup expected locator"] --> Found{"Row exists?"}
    Found -->|"No"| Missing["No current stored answer found"]
    Found -->|"Yes"| Open["Decrypt and validate payload"]
    Open --> State{"Encrypted answer state"}
    State -->|"answered"| Value["Return validated answer value"]
    State -->|"cleared"| Clear["Return explicit cleared state"]
    Open -->|"Authentication / identity failure"| Error["Recovery error"]
```

The locator index supports an atomic upsert for saving and batched primary-key
lookups for recovery. The save statement does not return historical answer
values. Database `INSERT`/`UPDATE` privileges, conflict handling, and any
column-level `SELECT` permission required by the exact SQL must be reviewed
together; “write-only” describes the intended application interface, not a
blanket claim about every PostgreSQL permission configuration.

Missing locators are expected for unsaved questions. Recover a clear as an
encrypted `cleared` state. Successful saves acknowledge response-store commit;
they do not require a matching core event or counter update.

## Response-store routing

Map the signed logical namespace to preconfigured pools or partitions. Reject
unknown namespaces locally. Preserve a durable mapping for recovery and store
migrations. Do not embed a DSN, secret reference requiring request-time lookup,
or arbitrary table name in capabilities.

## Deletion and retention

To delete a session's answers, retain its addressing secret and pinned question
identities long enough to derive the locator set, delete those rows, then
remove protected session material under a recoverable workflow. Outstanding
write capabilities must expire or be invalidated first if recreation is to be
prevented. Response deletion and core deletion cannot share a cross-database
foreign-key cascade.

Destroying key material first may leave ciphertexts that cannot subsequently
be enumerated. A response-only backup cannot reconstruct identities or session
grouping. Backup consistency, retention, and migration belong to
[key lifecycle](11-key-lifecycle.md).
