---
title: "6. Submission authorisation"
aliases: ["6. Submission authorisation"]
document_type: reference
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers: []
related_docs: ["Engineering ideas"]
---

# 6. Submission authorisation

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: linkage](05-cryptographic-linkage.md) · [Next: validation](07-answer-validation.md)

**Status: one signed JWT with complete answer definitions and a strictly
increasing snapshot revision are agreed. The definitions travel as one compiled,
compressed claim, compiled when a version is published (amended 10 December
2026). Exact JOSE profile remains open.**

## One submission credential

The trusted issuer signs one JWT. The save endpoint has public verification
keys only; it does not share an HMAC signing secret that would permit forging
authority. These credentials are distinct from Auth0 access tokens and the
repository's existing permission tokens.

There are no independently signed question segments, COSE objects, separate
validation documents or document-digest bindings. The answer definitions travel
inside the JWT on every save. Actual changing answer values remain outside it.

Proposed claims:

| Claim | Meaning |
| --- | --- |
| `iss`, `aud` | Trusted issuer and dedicated snapshot-save audience |
| `exp` | Required credential expiry |
| `jti` | Independent credential identifier, not the core session UUID |
| `purpose`, `protocol_version` | Submission-write purpose and supported immutable protocol |
| `session_public_key` | Complete hybrid recipient public key, in the frozen transport representation |
| `response_locator` | The authorised random 32-byte address |
| `store_namespace` | Locally configured response destination |
| `answer_definitions` | Complete pinned survey answer identities, typed constraints and validation facts, as one compiled string (below) |

The protocol fixes the hybrid encryption suite and validation profile. Avoid
contradictory independently selectable algorithms in claims. The signing
header has an allowlisted algorithm, configured key ID and dedicated token type.

The token contains no participant identity, core session ID, private keys or
symmetric encryption secrets. It is signed, and readable except for the compiled
`answer_definitions` claim, which needs decompressing. Its size is dominated by
the hybrid public key; the compiled definitions grow slowly with survey size.

## Compiled answer definitions

A survey version's answer definitions are compiled once, when the version is
published, and stored beside its content. Resolution reads the stored string
with the published version and signs it into the survey access token; session
start copies it from that token into the JWT unchanged. Start neither reads the
definitions from the database nor reads or validates the document.

```mermaid
flowchart LR
    Publish["Publish: validated document"] --> Compile["Compile definitions"]
    Compile --> Encode["Positional JSON, zstd, base64url"]
    Encode --> Store["survey_versions.answer_definitions"]
    Store --> Resolve["Resolution signs it into the access token"]
    Resolve --> Start["Session start copies it into the JWT"]
    Start --> Save["Save: verify JWT, then decode the claim"]
```

**Content.** One definition per answerable field. A definition carries the
field's key, its answer type, its authored bounds and, for a choice or matching
field, the keys it offers. Requiredness is not included: it is checked by the
respondent's client only, so any field may be omitted or cleared on save.

**Keys.** Field keys are integers from 1 to 65,535, unique within the survey
version. Option, prompt and match keys are integers from 0 to 255, unique within
their field. Keys mean nothing outside their version: every session is pinned to
one version, and the same key in another version is unrelated. A field's readable
`id`, unique within its version, is the handle for comparing fields across
versions.

**Encoding.** The claim is canonical unpadded base64url of one zstd frame. The
frame holds a JSON array with one positional array per definition: its type
first, then its fields in the order the protocol profile fixes. Every position
is written; an unset bound is `null`.

```text
[["integer",1,0,10],["choice",2,[0,1,2,3,4]],["boolean",3],["string",4,null,500]]
```

The exact field order of every type is part of the protocol profile (see
[profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md)). Changing it requires a new protocol
version and recompiling stored definitions, never a silent reinterpretation.

JWS defines no payload compression (the JOSE `zip` header applies to JWE only),
so this is a FlowForm claim format rather than a JOSE feature. The issuer signs
the compiled string; the verifier decodes it only after verifying the signature.

**Limits.** Publication refuses a version whose compiled claim exceeds 180 KiB
of base64url text, which leaves 16 KiB of the 256 KiB token for everything else
once the JWT encodes its payload. The decompressed JSON is bounded at 1 MiB.
Measured sizes: about 0.2 KB for 40 typical fields and 2 KB for 1,000.

**Why.** Compiling at publish moves the cost and the size check to the author's
action: a survey too large to submit is refused when published, not when a
respondent starts. Session start no longer parses the whole document. The claim
travels on every save, so a compact claim keeps every autosave small.

## Verification contract

1. Bound the request, JWT, definitions, answer collections and revision.
2. Verify JWT signature with a configured trusted key, then its type, purpose,
   issuer, audience, time claims and supported protocol.
3. Validate the hybrid public key, then decode the authenticated definitions
   under that protocol: check the claim's length, base64url-decode it,
   decompress with a bounded output and decode the positional definitions.
   Publication made the field keys unique. Treat duplicated outer fields as
   invalid or require exact equality.
4. Resolve the signed namespace through preconfigured routing.
5. Validate the entire current snapshot against the JWT definitions.
6. Encrypt with the authenticated public key and context including the revision.
7. Atomically insert or replace only when the revision is newer; acknowledge
   success only after commit.

Use [RFC 8725](https://www.rfc-editor.org/rfc/rfc8725.html) verification
practices. Never follow request-provided key URLs or fetch a key by making a
per-save core query. Unknown key IDs and profiles fail locally.

## Revision contract

The browser assigns an increasing revision to each new complete snapshot.
Retries keep the same revision and answer content. Revisions are positive
integers within a fixed range; the proposed storage range is signed 64-bit
positive integers. The transport representation must preserve integer precision.

| Stored state | Incoming write |
| --- | --- |
| No row | Insert any valid positive revision |
| Incoming revision greater than stored | Replace revision, protocol and encrypted payload atomically |
| Incoming revision equal to stored | No update; return a conflict error |
| Incoming revision lower than stored | No update; return a conflict error |

Gaps are allowed. There is no requirement to send the next integer or to match
an expected stored revision. Revision 12 arriving before 10 and 11 wins;
10 and 11 are subsequently rejected.

The comparison is part of one conditional upsert. It is not an application-level
read, a decryption step, or a core state lookup. Revision and ciphertext change
together, so concurrent honest writes retain the highest accepted revision.
See [data architecture](08-data-architecture.md) for the illustrative SQL.

Bind the clear revision into HPKE context; putting it solely inside ciphertext
would prevent SQL comparison. Client counters establish browser order, not
trusted time or proof that the answers are semantically more recent.

## Retries and acknowledgement loss

A failed transaction produces no success acknowledgement. Retrying the same
snapshot/revision can succeed if it did not commit and no newer write won.
If it already committed, an equal-revision retry is rejected.

A conflict therefore means the write is not newer; it does not prove that an
earlier attempt failed to persist. There is no equal-revision success replay,
mutation-ID deduplication, plaintext merge or exactly-once acknowledgement
contract. A new revision denotes a new snapshot, not a relabelled old retry.

## Expiry, completion and abandonment

The JWT grants bearer write authority until expiry. Completion in core does
not itself revoke an already issued token. Immediate closure or revocation
would require an additional gate outside this baseline.

There is no participant resumption or restoration in a new browser. A lost or
abandoned browser session is replaced with a new session, keys and locator.
Credential refresh for a continuously active browser, if needed, is a separate
open lifetime policy; it must not restore abandoned answers or reset an
existing session's revision sequence.

Cleanup must wait until all write authority for the abandoned session expires
or is invalidated. Merely deleting core state does not invalidate the JWT.
Signing-key withdrawal can invalidate many credentials, not selectively one.

## Signing is separate from encryption

The hybrid post-quantum requirement applies to encryption keys and wrapping.
It does not silently select a JWT signature algorithm. Freeze the JOSE signing
profile, key distribution, lifetimes, clock skew and size limits separately;
do not claim post-quantum authentication from X-Wing encryption.
