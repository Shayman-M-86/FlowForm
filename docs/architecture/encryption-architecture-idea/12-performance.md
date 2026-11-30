# 12. Performance and scalability

[Overview](README.md) · [Previous: key lifecycle](11-key-lifecycle.md) · [Next: privacy](13-privacy.md)

**Status: cost model and measurement plan, not benchmark results.**

## Work moves to issuance

This is a work model, not a latency benchmark. `n` means questions per session;
`s` means sessions in a result set.

```mermaid
flowchart LR
    subgraph Issuance["Once per session"]
        Setup["Generate and protect keys<br/>n locator derivations<br/>1 JWT + n segment signatures"]
    end
    subgraph Saving["Once per answer request"]
        Save["2 signature verifications<br/>Local validation + 1 HPKE encryption<br/>1 upsert transaction"]
    end
    subgraph Reading["Once per result operation"]
        Read["Survey unwraps by version<br/>Session secret recovery<br/>Up to s × n locator derivations"]
    end
    Setup -->|"Issued capabilities"| Save
    Save -->|"Encrypted rows"| Read
```

For a survey version with `n` answerable questions, session creation performs
one session key generation, one private-key wrap, one addressing-secret
protection, `n` locator derivations, one JWT signature, and `n` question-segment
signatures. It reads the core definition and writes the core session. The
symmetric linkage default may require a KMS unwrap on a cold issuer path.

The session JWT stays constant in size with question count, but the whole
credential bundle has O(n) segments and signing work. Large permitted-value
lists also increase segment size. Issuing only a subset is possible, but staged
issuance introduces additional core interactions and eligibility policy.

## Per-answer path

The baseline save request performs two signature verifications, bounded local
validation, one fresh HPKE encryption, and one response upsert transaction.
It has no application database reads or KMS calls. Its work depends on answer
and constraint sizes, not on historical session state.

Removing network/key retrieval can reduce tail latency. Public-key operations
and repeated signatures add CPU work compared with a warm symmetric-key path.
Measure both effects; neither “public key is quick” nor “stateless is faster”
is an established performance result.

## Recovery cost

For `s` sessions and `n` possible slots per session, full recovery derives up to
`s × n` locators, even if many slots were never saved. It performs a private-key
and addressing-secret recovery per session, with survey-level unwraps shared
within the operation. Answer rows can be fetched in bounded batches per store.

Bound batch sizes and stream exports to avoid holding the entire survey's
plaintext in memory. Core pagination and limited parallelism control resources;
each concurrent database task needs its own session under repository conventions.

## Scaling and concurrency

```mermaid
flowchart TD
    Traffic["Answer requests"] --> Balance["Load distribution"]
    Balance --> A["Save instance A"]
    Balance --> B["Save instance B"]
    Balance --> C["Save instance C"]
    Config["Same public verification keys<br/>Profiles + routing + clock policy"] -.-> A
    Config -.-> B
    Config -.-> C
    A --> DB[("Response store<br/>Locator uniqueness + atomic upserts")]
    B --> DB
    C --> DB
```

The instances share configuration and durable storage, without sharing
per-session encryption or addressing secrets.

Save instances scale independently when they have the same verification trust,
supported profiles, routing configuration, and clock policy. They require no
shared per-session cryptographic cache. Connection pools, signature CPU,
response-store capacity, and request admission remain capacity constraints.

The database's locator uniqueness handles one-row ownership under concurrent
upserts. Last committed write wins under the baseline. A revision-aware
conditional write changes that contract and must be benchmarked separately.

Sharding can use a stable routing function of the locator plus signed logical
namespace. Resharding requires a durable routing transition so active
capabilities and historical recovery continue to address the same logical
store. Do not add a request-time core lookup to discover a shard.

## Measurement plan

| Measure | Cases |
| --- | --- |
| Issuance latency and bundle bytes | Small/large definitions, large choice sets, cold/warm linkage protection |
| Verification CPU | Both token formats, invalid signatures, unknown key IDs, bounded worst-case segments |
| Encryption throughput | Typical/max answer sizes, fresh HPKE context per overwrite |
| Save latency and throughput | Single/many instances, hot locator contention, pool exhaustion, database retries |
| Recovery cost | Sparse/dense sessions, mixed key versions, bounded batch sizes, streaming exports |
| Failure behaviour | Lost acknowledgements, expiry/skew, KMS unavailable during issuance/recovery, response-store outage |

Inspect database/network traces for cold and warm saves to verify the claimed
access pattern. Include the main API's actual middleware, guards, telemetry,
and dependency injection; a standalone encryption microbenchmark cannot prove
the endpoint contract.
