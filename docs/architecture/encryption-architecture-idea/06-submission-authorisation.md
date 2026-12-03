# 6. Submission authorisation

[Overview](README.md) · [Previous: linkage](05-cryptographic-linkage.md) · [Next: validation](07-answer-validation.md)

**Status: one signed JWT with complete answer definitions and a strictly
increasing snapshot revision are agreed. Exact JOSE profile and limits remain open.**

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
| `iat`, `nbf`, `exp` | Issuance and bounded validity window |
| `jti` | Independent credential identifier, not the core session UUID |
| `purpose`, `protocol_version` | Submission-write purpose and supported immutable protocol |
| `session_public_key` | Complete hybrid recipient public key, in the frozen transport representation |
| `response_locator` | The authorised random 32-byte address |
| `store_namespace` | Locally configured response destination |
| `answer_definitions` | Complete pinned survey answer identities, typed constraints and validation facts |

The protocol fixes the hybrid encryption suite and validation profile. Avoid
contradictory independently selectable algorithms in claims. The signing
header has an allowlisted algorithm, configured key ID and dedicated token type.

The token contains no participant identity, core session ID, private keys or
symmetric encryption secrets. It is signed and readable. Its size grows with
survey complexity and the hybrid public key; set bounds accordingly.

## Verification contract

1. Bound the request, JWT, definitions, answer collections and revision.
2. Verify JWT signature with a configured trusted key, then its type, purpose,
   issuer, audience, time claims and supported protocol.
3. Validate the hybrid public key and authenticated definitions under that
   protocol. Treat duplicated outer fields as invalid or require exact equality.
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
