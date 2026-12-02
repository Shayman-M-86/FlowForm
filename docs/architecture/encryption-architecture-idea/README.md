# FlowForm encryption architecture idea

**Status: proposed architecture, not implemented.** Updated 30 November 2026.

This proposal combines hierarchical asymmetric encryption, deterministic answer
addressing, and signed submission authorisations. Its purpose is to let an answer
save endpoint validate, encrypt, and store a response without reading session or
survey records, recovering private keys, or maintaining session caches.

The endpoint initially belongs to the main API. “Submission worker” in earlier
notes means this ingestion responsibility; a separate service or queue is not a
requirement. Core remains responsible for issuing authority and preserving the
information needed for authorised historical recovery.

## The idea at a glance

The design separates three questions:

| Concern | Mechanism | Result |
| --- | --- | --- |
| Who can read answers? | Survey and session encryption key pairs | The save endpoint encrypts with a public key; recovery requires protected private keys |
| Where does an answer belong? | A random session addressing secret and HMAC | Core can reconstruct answer locations without persisting a response-side session relationship |
| What may this request write? | A session JWT and signed question segment | The save endpoint receives authenticated authority, location, and validation constraints |

Public keys permit encryption; they do not grant write authority. A locator is a
storage address; it does not grant write authority either. The signed tokens
grant that authority. These mechanisms remain independently versioned.

```mermaid
flowchart TD
    Request["One answer-save request"]
    Request --> Authority["May it write?<br/>Verify JWT and question signature"]
    Request --> Address["Where does it write?<br/>Use the signed locator"]
    Request --> Privacy["Who can later read it?<br/>Encrypt to the session public key"]
    Authority --> Save["Validate, encrypt, and upsert"]
    Address --> Save
    Privacy --> Save
```

## High-level lifecycle

1. **Create a survey.** Generate an independent survey encryption key pair.
   Store its public key in core and protect its private key with AWS KMS. Create
   separate survey linkage protection material.
2. **Start a session.** Generate an independent session encryption key pair and
   a random session addressing secret. Encrypt the session private key using the
   survey public key. Protect the addressing secret under the survey linkage
   key. Persist both protected values alongside the session in core.
3. **Issue authorisations.** Derive one locator per question from the addressing
   secret and the question UUID. Issue a signed session JWT containing the
   session public key, and independently signed question segments containing
   their locators and validation constraints. Commit core before returning them.
4. **Save answers.** The participant sends both tokens and one answer. The save
   endpoint verifies authority, validates the answer, encrypts it, and upserts it
   at the signed locator. There is no session-start write to the response store.
5. **Read results.** An authorised recovery operation unwraps the survey keys,
   recovers each session's private key and addressing secret, reconstructs its
   locators from its pinned survey version, fetches answers in batches, and
   decrypts them.

```mermaid
flowchart LR
    Core[Core: session creation] -->|JWT and question segments| Client[Participant]
    Client -->|tokens and plaintext answer over TLS| Save[Answer save endpoint]
    Save -->|encrypted answer at signed locator| Response[(Response database)]
    Core -->|session and protected secrets| DB[(Core database)]
    DB --> Recovery[Authorised recovery]
    KMS[AWS KMS] -->|unwrap survey material| Recovery
    Recovery -->|reconstructed locator batch| Response
    Response -->|ciphertexts| Recovery
```

## What is persisted

Core owns the identity and survey relationships, the exact survey version used
by a session, public encryption keys, protected private encryption keys, and
protected addressing secrets. The response database owns independent encrypted
answer rows keyed by opaque locators. There is no response envelope, response
session identifier, or foreign key connecting these databases.

The session addressing secret and pinned question identities are sufficient to
reconstruct the relationship. Ordinary result retrieval therefore needs no
response-side scan or stored list of answer locators. See the
[data architecture](08-data-architecture.md) for logical records and indexes.

```mermaid
flowchart LR
    subgraph Core["Core database: relationships and recovery material"]
        Session["Session + pinned survey version"]
        Keys["Protected private key<br/>Protected addressing secret"]
        Session --- Keys
    end
    Keys --> Recover["Authorised recovery<br/>Reconstruct locations and decrypt"]
    Recover -->|"Look up L1 and L2"| Rows
    subgraph Response["Response database: independent encrypted rows"]
        Rows["L1 → ciphertext<br/>L2 → ciphertext"]
    end
```

The arrow between stores is an application recovery operation, not a database
foreign key. Session creation writes only the core side.

## What stateless saving means

Each save request carries everything needed for its authorisation, validation,
and encryption. The endpoint uses configured public verification keys, an
allowlisted protocol profile, its clock, and a response-store write connection.
It performs no application-level database reads, private-key recovery, KMS call,
address derivation, survey lookup, or per-session cache lookup.

The database still maintains durable state and performs the internal work of an
upsert. Rate limiting and operational controls may also maintain shared state.
Those are separate from the session-independent save decision.

Saving to a deterministic locator gives one current row per answer slot. Fresh
encryption produces different ciphertext on retries, and last database write
wins. Strict replay suppression, stale-write prevention, immediate revocation,
and immediate closure after completion require additional mechanisms; the
baseline does not claim them.

```mermaid
flowchart LR
    Input["JWT + question segment<br/>+ answer"] --> Verify["Verify both signatures<br/>and their binding"]
    Verify --> Validate["Validate signed constraints"]
    Validate --> Encrypt["Encrypt with public key"]
    Encrypt --> Upsert["Upsert at signed locator"]
    Upsert --> Ack["Acknowledge after commit"]
    Config["Local public keys<br/>Profiles + routing + clock"] -.-> Verify
    Config -.-> Upsert
```

## Reading guide and ownership

Each subject has one authoritative home below. The lifecycle references those
contracts rather than redefining them.

| Document | Owns |
| --- | --- |
| [1. Architectural objectives](01-objectives.md) | Goals, constraints, and acceptance criteria |
| [2. Threat model and trust boundaries](02-threat-model.md) | Trusted roles, compromise scenarios, and security limits |
| [3. Cryptographic key hierarchy](03-key-hierarchy.md) | Key inventory, ownership, protection, and relationships |
| [4. Encryption protocol](04-encryption-protocol.md) | HPKE usage, payloads, authenticated context, and ciphertext format |
| [5. Cryptographic linkage](05-cryptographic-linkage.md) | Addressing secrets, HMAC input, domain separation, and reconstruction |
| [6. Submission authorisation](06-submission-authorisation.md) | JWTs, question segments, signature verification, binding, and expiry |
| [7. Answer validation](07-answer-validation.md) | Typed constraints, structural checks, and limits of local validation |
| [8. Data architecture](08-data-architecture.md) | Core/response records, relationships, indexes, and routing |
| [9. Component responsibilities](09-component-responsibilities.md) | Service placement, permissions, and resource access |
| [10. Execution lifecycle](10-execution-lifecycle.md) | Creation, saving, completion, recovery, and deletion sequencing |
| [11. Key lifecycle and recovery](11-key-lifecycle.md) | Rotation, destruction, backup, and migration |
| [12. Performance and scalability](12-performance.md) | Cost model, measurements, concurrency, and scaling |
| [13. Privacy and information leakage](13-privacy.md) | Observable metadata, retained tokens, and telemetry boundaries |
| [Design decisions and open questions](design-decisions.md) | Reconciled source conflicts, proposed defaults, and unresolved decisions |

For a visual first pass, follow the [key protection diagram](03-key-hierarchy.md#protection-relationships),
[locator examples](05-cryptographic-linkage.md#locator-derivation),
[token binding](06-submission-authorisation.md#verification-contract),
[database diagrams](08-data-architecture.md#core-relationships), and
[lifecycle sequences](10-execution-lifecycle.md#session-creation).

## Terminology and design status

**Session** and **submission session** mean one attempt against one immutable
survey definition. A **question segment** is a signed CBOR/COSE object, not
another JWT. A **session addressing key** is a symmetric secret used by HMAC.
A **survey linkage key** protects those session secrets; it is separate from
the survey's asymmetric encryption key pair. **Wrapping** means protecting key
material through encryption.

**Baseline** denotes a direction established by the supplied revised design.
**Proposed default** denotes a concrete choice made here to complete that
direction; it can change. **Open** denotes a decision still needed before
implementation. All three describe a proposal, not deployed behaviour.

The introductory asymmetric-only notes placed session secrets in a response
envelope and encrypted the JWT. The later combined design and pasted summary
supersede those points: session secrets live in core, the envelope is removed,
and the authorisation tokens are signed and readable.

## Relationship to this repository

This is an isolated design proposal. The existing
[codebase map](../codebase-map.md), [survey mappings](../../../app/models/orm/survey.py),
and [permission token implementation](../../../app/api/guards/permissions/tokens.py)
describe different, existing responsibilities. The survey version mapping
currently stores a JSON `content` document; a separate question table is not
assumed here. Stable question UUIDs and a retained immutable published document
are requirements for implementing this proposal.

The existing Auth0 and permission tokens must not be accepted as submission
credentials. The core and response ORM mappings follow this proposal (see
[decisions taken](design-decisions.md#decisions-taken)). There is still no
schema migration, cryptographic implementation, or deployment configuration.
https://chatgpt.com/share/6b0d131f-63a8-83ec-a8be-829df5ba32eb
https://chatgpt.com/share/6b0d1332-db2c-83ec-a362-5fb64de454ae
https://chatgpt.com/share/6b0d134e-c7d4-83ec-88c7-ec829c8042e9
