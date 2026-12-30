---
title: "12. Performance and scalability"
aliases: ["12. Performance and scalability"]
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

# 12. Performance and scalability

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: key lifecycle](11-key-lifecycle.md) · [Next: privacy](13-privacy.md)

**Status: revised cost model and measurement plan, not benchmark results.**

## Work distribution

For n answerable slots in one session:

- Issuance generates one independent hybrid session pair and random locator,
  seals the private material to `PK_survey` and the locator to `PK_link`, and
  signs one JWT. It uses public keys only: from the shared Rust public-key cache, or one
  key read on a miss, with no KMS call.

- The JWT contains O(n) answer definitions. It is sent on every save.
- Each save verifies one signature, validates the complete current snapshot,
  performs one fresh hybrid HPKE encryption and executes one conditional upsert.

- Recovery opens the private material and locator, fetches one snapshot and
  decrypts the whole answer set. Multiple sessions can be fetched in batches.

There are no per-question HMACs, question-segment signatures or historical
key-recovery calls on the save or issuance path. Only recovery and cleanup need
KMS. Stateless handlers still consume signature CPU, database connections and
storage bandwidth.

## Storage arithmetic

Illustration: 30 answers, each with 64 bytes of individually serialized
plaintext. Excludes snapshot-container changes, locators, protocol/revision
columns, indexes, row overhead and core key storage.

| Construction | Calculation | Bytes | KiB |
| --- | --- | --- | --- |
| Individual X25519 HPKE answers | 30 × (64 + 32 + 16) | 3,360 | 3.28 |
| Individual pure ML-KEM-768 HPKE answers, comparison only | 30 × (64 + 1,088 + 16) | 35,040 | 34.22 |
| One pure ML-KEM-768 snapshot, comparison only | 1,920 + 1,088 + 16 | 3,024 | 2.95 |
| One preferred X-Wing snapshot | 1,920 + 1,120 + 16 | 3,056 | 2.98 |

The pure ML-KEM snapshot comparison saves 91.4% versus individual pure ML-KEM
answers. The hybrid snapshot saves about 91.3% against that same baseline.
Pure ML-KEM is an arithmetic comparison, not the selected encryption direction.

X-Wing stores one 1,120-byte encapsulation per current submission, plus the
AEAD tag. Its 1,216-byte public key also increases JWT/core bytes. Complete
hybrid private material and its survey-key wrap increase core storage; derive
those lengths from the final key encoding.

There is one stored snapshot encapsulation, not one encapsulation for the
entire lifecycle: every save creates fresh encryption material. Survey-key
wrapping has its own encapsulations in core.

## Write amplification

Changing one answer retransmits, revalidates, encrypts and writes the entire
snapshot. For one save after each of n sequential answers, growing snapshots
contain n(n+1)/2 answer instances; with 30 answers that is 465 rather than 30.
This counts values, not exact network bytes: each request also repeats the JWT,
and early snapshots may have explicit unanswered-state framing.

Debounce/coalesce autosaves in the browser while preserving revision order.
Rejecting an old revision at SQL time can still incur prior parsing,
verification, validation and encryption work.

Measure request size, CPU, PostgreSQL row/TOAST rewrites, WAL/replication,
backups and contention. One live row does not imply that old ciphertexts are
immediately removed from physical storage or history.

## Scaling and contention

Save instances share configured verification keys, profiles and namespace
routing, without session crypto caches. Locator uniqueness and the atomic
revision predicate ensure the greatest accepted revision survives honest
concurrent writes. Out-of-order requests, retries and gaps are expected.

All edits to one submission contend on one row. Separate sessions remain
independent. There is no merge or multiple-browser coordination protocol.

Shard by a stable function of locator plus authenticated namespace. Retain
historical logical routing through resharding without introducing per-save core
lookups. Bound recovery batches and plaintext memory; each concurrent database
task uses its own session.

## Measurement plan

| Measure | Cases |
| --- | --- |
| Issuance | Hybrid generation, two public-key seals, public-key cache hit and miss, small/large JWT definitions |
| Request cost | Repeated JWT plus growing snapshots, typing, debounce and large choice lists |
| Verification/validation CPU | One JWT, invalid signatures, complete-snapshot constraints and worst-case bounded inputs |
| Hybrid encryption | Typical/max snapshots, fresh context per save, private-key wrapping and restoration |
| Persistence | Conditional upserts, hot-row contention, gaps, equal/lower revisions, WAL and TOAST |
| Recovery/cleanup | Bounded multi-session batches, missing rows, abandoned data and retired key versions |
| Failures | Lost acknowledgements, token expiry/skew, store outage, KMS failure outside saving, interrupted cleanup |

Include middleware, guards, telemetry and dependencies in a cold/warm save
trace. A crypto microbenchmark alone cannot prove the no-core-read contract or
application throughput. Set maximum JWT/survey/snapshot sizes and latency
targets from these measurements before deployment.
