# 5. Cryptographic linkage

[Overview](README.md) · [Previous: encryption](04-encryption-protocol.md) · [Next: authorisation](06-submission-authorisation.md)

**Status: random per-session addressing and precomputed locators are baseline;
the domain-separated input below is a proposed default.**

## Addressing secret and survey protection

Generate an independent random 32-byte `K_address` when creating a session.
Encrypt it under the survey's separate `K_link` and store that protected value
in core alongside the session. This is generation of a new secret, followed by
derivation of addresses; `K_address` is not derived from the session ID.

The survey linkage key enables recovery of the protected session secret. Once
someone possesses `K_address`, they can calculate that session's locators
without `K_link`. The accurate guarantee is that recovering the secret from
stored core material requires the survey protection path. Workers and
participants receive only the individual authorised locators.

## Locator derivation

The same question has a different address in each independently keyed session:

```mermaid
flowchart LR
    Q["Question UUID Q1"]
    Domain["Purpose + addressing version"]
    KA["Session A secret"] --> HA["HMAC-SHA256"]
    KB["Session B secret"] --> HB["HMAC-SHA256"]
    Q --> HA
    Q --> HB
    Domain --> HA
    Domain --> HB
    HA --> LA["Locator A1<br/>Session A's answer to Q1"]
    HB --> LB["Locator B1<br/>Session B's answer to Q1"]
```

Proposed formula:

```text
locator = HMAC-SHA256(
    key = K_address,
    message = Encode("flowform/answer-location", addressing_version,
                     question_uuid_bytes)
)
```

HMAC uses a secret key, as described in [RFC 2104](https://www.rfc-editor.org/rfc/rfc2104.html).
Here it is used as a deterministic pseudorandom address function. Keep its full
32-byte output as the indexed locator. Domain separation reserves this key use
for answer addressing and permits explicit protocol evolution.

Use the fixed 16-byte UUID representation inside a versioned, unambiguous
encoding. The exact `Encode` contract is frozen with the protocol before
implementation. Base64url is a possible transport representation; binary bytes
are the database representation. Never hash whichever textual UUID spelling
the client supplied.

Independent session secrets make the same question UUID map to different
locators in different sessions. Within one session, the same UUID always maps
to the same locator. Randomness makes accidental address collision negligible,
but conflicting locators caused by implementation or key-management errors
still require operational handling.

## Question identity requirements

The baseline is one answer slot per question per session. The pinned published
survey document must retain unique question UUIDs and an addressing version.
Ordering and display keys must not be used as identities.

Repeated question instances, grids with independently saved cells, and loops
need an explicit stable slot identity, such as a typed question/instance tuple.
They cannot share the plain question-UUID formula without overwriting each
other. Their support is open; do not silently add a client-controlled slot
suffix.

## Issuance and recovery

```mermaid
flowchart TD
    Core["Core: protected session addressing secret"]
    Link["Recovered survey linkage key"] --> Open["Open addressing secret"]
    Core --> Open
    Open --> Key["K_address for this session"]
    Definition["Pinned survey version<br/>Question UUIDs Q1, Q2, Q3"] --> Derive["Recompute expected locators"]
    Key --> Derive
    Derive --> Fetch["Batch lookup: L1, L2, L3"]
    Fetch --> Results["Found ciphertexts + missing rows"]
```

The survey linkage key protects access to the session secret. Locator derivation
itself uses only the recovered session secret and the pinned question identities.

The issuer derives locators from the pinned definition and signs each into its
question segment. The save endpoint writes to that authenticated address; it
does not prove the HMAC calculation or know its secret.

Recovery opens `K_address`, enumerates the same version's answerable questions,
and derives the expected locator set for batch reads. Preserve the version's
UUIDs even after the survey is republished, archived, or removed from normal
editing. A missing response row means no current stored answer was found;
it does not prove whether a respondent attempted a failed save.

## Privacy and routing

Locators grant no write authority by themselves. A retained question segment
does reveal its locator, so privacy claims must account for token retention.
No daily rotating cross-database linkage secret is required by this design.
Versioned survey linkage protection and addressing formats still require a
lifecycle.

A logical response-store namespace is selected and authenticated at issuance.
It must never be an arbitrary client-selected DSN, URL, SQL table, or schema.
Physical routing is owned by [data architecture](08-data-architecture.md).
