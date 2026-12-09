# Immutable submission profile 1

Frozen 8 December 2026. Source implementations are
`app/capabilities/encryption/{keys,snapshots,survey_keys,validation,tokens}.py`,
`app/models/schema/submissions.py` and the answer models in
`app/models/schema/survey_document/{response,validation}/`. Stored recovery fixture:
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

- Survey and session pairs are independently generated ML-KEM-768 and X25519
  components. Private encoding: 64-byte ML-KEM seed followed by 32-byte X25519
  private scalar. This 96-byte application encoding is not the standard X-Wing
  32-byte seed representation. Public encoding: 1,184-byte ML-KEM public key
  followed by 32-byte X25519 public key.
- Session-private-key protection and snapshot protection use the hybrid suite
  above. A fresh encapsulation is generated on each call. Output is the library's
  `enc || ciphertext`: 1,120-byte encapsulation and a 16-byte AEAD tag in addition
  to plaintext. A protected 96-byte private key is 1,232 bytes.
- Linkage keys and response locators are independently random 32-byte values.
  AES-256-GCM locator protection uses a fresh random 12-byte nonce and stores
  `nonce || ciphertext || tag`, 60 bytes total. The locator context below is AAD.
- Survey private/linkage material is KMS symmetric-encrypted with the exact
  context below. Store the unmodified ciphertext and the returned actual key ARN
  for each secret. Each newly provisioned survey key version generates both
  secrets afresh; copying ciphertext into another contextual version is forbidden.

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

locator AES-GCM AAD:
CBOR(["flowform:response-locator", 1, environment, survey_id,
      session_uuid_text, survey_key_version])
```

The single-shot HPKE API uses these bytes as `info`, with no separate application
AAD. KMS encryption context is an unordered string map with exactly these names:

```text
environment = deployment identifier
purpose = "flowform:survey-private-key" OR "flowform:survey-linkage-key"
survey = decimal survey ID
key_version = decimal survey key version
protocol = "1"
```

## Snapshot plaintext and validation

Plaintext is deterministic CBOR encoding of the JSON-compatible snapshot model:
`{"answers": [...]}`. Entries are sorted by field UUID bytes before encoding.
UUID values and dates are canonical strings. Answered entries have exactly
`field_uuid`, `state="answered"`, `answer_value`; cleared entries have exactly
`field_uuid`, `state="cleared"`. Omitted fields are unanswered in this replacement.

Constraints and option IDs come from the pinned field's authenticated definition,
never the answer. Supported specifications are string, integer, finite number,
boolean, calendar date, choice, choice set and matching. Integer answers are bounded by
absolute value 9007199254740991. Numbers preserve the existing finite binary
floating-point semantics; no decimal step rule is implied. Text length counts
Python Unicode code points; values are not trimmed or Unicode-normalized.
Date values must be exact YYYY-MM-DD. Choices use UUIDs, require membership in
the signed list, and selection sets cannot contain duplicates. A matching answer is
`{"pairs": [{"prompt_uuid", "match_uuid"}, ...]}`: each prompt and match must be in
the field's signed prompt and match lists, a prompt appears at most once, and a
match repeats unless the author sets `distinctMatches`; `minPairs`/`maxPairs`
bound the pair count. Matching was added to profile 1 on 9 December 2026 as a
new definition shape; earlier tokens and ciphertexts are unaffected. Repeated
instances and dynamic rule/workflow execution are unsupported.

Draft saves do not enforce requiredness. Duplicate/unknown fields, invalid states,
extra members and invalid values fail before persistence. Boundaries: 1,000
definitions/answers, 100 options per choice field, existing 10,000-character text
and shared collection limits, 1 MiB encoded plaintext, 256 KiB JWT, 2 MiB request.
Malformed/oversized recovered plaintext is not returned as a partial result.

## Credential and persistence binding

JOSE uses Ed25519, `alg=EdDSA`, `typ=flowform-submission+jwt`, a bounded configured
`kid`, and no other header members. All required claims and the exact endpoint
contract are in [submission-endpoints.md](submission-endpoints.md). Binary claims
use canonical unpadded base64url. Validation uses an allowlisted issuer/audience,
30-second skew, `nbf=iat`, and the profile's seven-day maximum lifetime.
The save role receives only trusted public verification keys.

Response rows store only locator, protocol 1, positive BIGINT revision and encrypted
payload. Revisions use canonical decimal strings on HTTP transport. A single
conditional upsert accepts only a greater revision, including gaps. Recovery binds
the stored revision to the protected locator and pinned profile, verifies the
recovered recipient key, and validates plaintext against the retained definition.

No signature quantum-security or rollback detection is implied by the hybrid KEM.
Expiry, lifecycle completion and cleanup retain the limitations described by the
endpoint contract. Production database/KMS checks are separate from format fixtures.
