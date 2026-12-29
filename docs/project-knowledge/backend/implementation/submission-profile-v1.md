---
title: "Immutable submission profile 1"
aliases: ["Immutable submission profile 1"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: ["../../../../backend/app/capabilities/encryption/protocol.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# Immutable submission profile 1

Frozen 8 December 2026; redrafted in place 10 December 2026, before any real
responses were stored, for integer keys, typed answers and compiled definitions;
redrafted in place again 12 December 2026, still before any real responses, for
an asymmetric linkage key pair in place of the symmetric linkage key.
Source implementations are
`app/capabilities/encryption/{keys,snapshots,survey_keys,tokens}.py` and the
answer and definition models in `app/models/schema/survey_document/{answers,definitions}.py`. Stored recovery fixture:
`tests/fixtures/submission_profile_v1.json`. The fixture contains test secrets,
never deployment keys. Its context/plaintext bytes and historical ciphertexts
must remain readable after upgrades.

This is a FlowForm application format, using cryptography 50.0.2's
`Suite(KEM.MLKEM768_X25519, KDF.HKDF_SHA256, AEAD.AES_256_GCM)` single-shot base
API. The backend implements the hybrid KEM/combiner; the application does not
assemble an alternative KEM or nonce schedule. This reference and the fixture
define profile interoperability; upstream draft/library updates do not silently
change stored profile 1. Verify fixtures before upgrading the locked dependency.
Changes to these encodings/semantics require a new application profile number.

## Keys and framing

- Survey encryption, survey linkage and session pairs are independently generated ML-KEM-768 and X25519
  components. Private encoding: 64-byte ML-KEM seed followed by 32-byte X25519
  private scalar. This 96-byte application encoding is not the standard X-Wing
  32-byte seed representation. Public encoding: 1,184-byte ML-KEM public key
  followed by 32-byte X25519 public key.
- Session-private-key protection, locator protection and snapshot protection
  use the hybrid suite above. A fresh encapsulation is generated on each call.
  Output is the library's `enc || ciphertext`: 1,120-byte encapsulation and a
  16-byte AEAD tag in addition to plaintext. A protected 96-byte private key is
  1,232 bytes.
- Response locators are independently random 32-byte values, sealed to the
  survey linkage public key (`PK_link`): 1,168 bytes. The locator context below is
  the HPKE `info`.
- Both survey private keys (encryption and linkage, 96 bytes each) are KMS
  symmetric-encrypted with the exact context below, each under its own KMS key.
  Store the unmodified ciphertext and the returned actual key ARN for each
  secret. Each newly provisioned survey key version generates both pairs afresh;
  copying ciphertext into another contextual version is forbidden.

## Authenticated contexts

`CBOR` below means `cbor2.dumps(array, canonical=True)`: deterministic CBOR,
definite lengths, no compression or padding. UUIDs in contexts are canonical
lowercase hyphenated text. Public keys/locators are byte strings. Numbers are
integers. Environment is a stable 1..64 character deployment identifier matching
`[a-zA-Z0-9_-]+`; namespace has that same syntax and identifies infrastructure.

```text
snapshot HPKE info:
CBOR(["flowform:submission-snapshot", 1, namespace, locator, revision])

session private HPKE info:
CBOR(["flowform:session-private-key", 1, environment, survey_id,
      session_uuid_text, survey_key_version, session_public_key])

locator HPKE info:
CBOR(["flowform:response-locator", 1, environment, survey_id,
      session_uuid_text, survey_key_version])
```

The single-shot HPKE API uses these bytes as `info`, with no separate application
AAD. KMS encryption context is an unordered string map with exactly these names:

```text
environment = deployment identifier
purpose = "flowform:survey-private-key" OR "flowform:survey-linkage-private-key"
survey = decimal survey ID
key_version = decimal survey key version
protocol = "1"
```

## Snapshot plaintext and validation

Plaintext is deterministic CBOR encoding of the JSON-compatible snapshot model:
`{"answers": [...]}`. Entries are sorted by field key before encoding. Dates are
canonical strings; keys are integers. Each entry names its field by
`field_key` and declares its answer type in `type`, matching the field's answer
spec, so the value is decoded as that type only:

```text
answered: {"type": <answer type>, "field_key": <key>, "state": "answered", "answer_value": <value>}
cleared:  {"type": "cleared", "field_key": <key>, "state": "cleared"}
```

Omitted fields are unanswered in this replacement. Answer types and values:

| `type` | `answer_value` |
| --- | --- |
| `string` | Text, at most 10,000 code points |
| `integer` | Integer within absolute value 9007199254740991; never a float or boolean |
| `number` | Integer in that range, or a finite binary float |
| `boolean` | `true` or `false` |
| `date` | Exact `YYYY-MM-DD` |
| `choice` | One option key |
| `choice_set` | Array of distinct option keys, at most 100 |
| `matching` | `{"pairs": [{"prompt_key", "match_key"}, ...]}`, each prompt at most once, at most 100 pairs |

Keys are integers: field keys 1..65535, unique within the survey version;
option, prompt and match keys 0..255, unique within their field. Keys are scoped
to the pinned version and mean nothing in another version.

Constraints and offered keys come from the pinned version's authenticated
definitions, never the answer. Numbers preserve finite binary floating-point
semantics; no decimal step rule is implied. Text length counts Python Unicode
code points; values are not trimmed or Unicode-normalized. A matching answer's
match may repeat unless the author set `distinctMatches`. Repeated instances and
dynamic rule/workflow execution are unsupported.

Saves never enforce requiredness: requiredness is checked by the respondent's
client only, and definitions do not carry it. Duplicate/unknown fields, a type
that differs from the definition's, invalid states, extra members and invalid
values fail before persistence. Boundaries: 1,000 definitions/answers, 100
options per choice field, existing 10,000-character text and shared collection
limits and the 2 MiB HTTP request limit. Encoded snapshots, JWTs and compiled
definitions have no additional byte caps; recovery constructs the canonical snapshot model.

## Compiled answer definitions

The `answer_definitions` claim is a string: canonical unpadded base64url of one
zstd frame containing JSON. Publication compiles it from the validated document
and stores it in `survey_versions.answer_definitions`; resolution copies it into
the survey access token and session start copies it from there into the JWT. The JSON is an array of positional definitions. Each starts with
its type, then its fields in exactly this order:

| Type | Positional fields after the type |
| --- | --- |
| `string` | `field_key`, `min` length, `max` length |
| `integer` | `field_key`, `min`, `max` |
| `number` | `field_key`, `min`, `max` |
| `boolean` | `field_key` |
| `date` | `field_key`, `min`, `max` (YYYY-MM-DD) |
| `choice` | `field_key`, `allowed_options` (array of keys) |
| `choice_set` | `field_key`, `allowed_options`, `min` selections, `max` selections |
| `matching` | `field_key`, `allowed_prompts`, `allowed_matches`, `min` pairs, `max` pairs, `distinct_matches` |

Every position is written: an unset bound is `null`, and `distinct_matches`
is `true` or `false`. Key arrays are sets, written in no particular order.
Example:

```text
[["integer",1,0,10],["choice",2,[0,1,2,3,4]],["boolean",3],["string",4,null,500]]
```

The verifier decodes the claim only after the JWT signature verifies. The
libraries decompress and reconstruct typed definitions without separate size
or frame-count checks. Field counts, field identities and interaction/spec
compatibility are established by the authored survey model and trusted thereafter. Changing this
field order or encoding requires a new profile number.

## Credential and persistence binding

JOSE uses Ed25519, `alg=EdDSA`, `typ=flowform-submission+jwt`, a configured
`kid` selecting a trusted verification key. All required claims and the exact endpoint
contract are in [submission-endpoints.md](submission-endpoints.md). Binary claims
use canonical unpadded base64url. Validation uses an allowlisted issuer/audience,
30-second skew and a required expiry. New credentials omit `nbf`; PyJWT validates
the signature, algorithm, issuer, audience and expiry.
The save role receives only trusted public verification keys.

Response rows store only locator, protocol 1, positive BIGINT revision and encrypted
payload. Revisions use canonical decimal strings on HTTP transport. A single
conditional upsert accepts only a greater revision, including gaps. Recovery binds
the stored revision to the protected locator and pinned profile, verifies the
authenticated encryption contexts, and returns the canonical stored snapshot.

No signature quantum-security or rollback detection is implied by the hybrid KEM.
Expiry, lifecycle completion and cleanup retain the limitations described by the
endpoint contract. Production database/KMS checks are separate from format fixtures.
