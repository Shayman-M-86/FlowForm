---
title: "13. Privacy and information leakage"
aliases: ["13. Privacy and information leakage"]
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

# 13. Privacy and information leakage

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Previous: performance](12-performance.md) · [Decisions](design-decisions.md)

**Status: revised disclosure model. All answers are intentionally grouped into
one encrypted submission snapshot.**

## Observable information

| Observer/source | Observable information |
| --- | --- |
| Participant/browser | Complete current plaintext, signed JWT, hybrid public key, locator, definitions and revision |
| Save endpoint | The complete plaintext snapshot on every save, JWT metadata and network/timing information |
| Core database | Identity/survey/session relationships, public keys, protected private material and protected locator, lifecycle metadata |
| Response database | One opaque row per submission, locator, clear protocol/revision, ciphertext lengths and access patterns |
| Authorised recovery | Permitted historical plaintext and relationships |
| Cleanup worker | Eligible core sessions and recovered locators; no answer decryption required |
| Telemetry/backups | Whatever is retained, potentially including cross-boundary correlation |

## Snapshot grouping

The earlier independent-answer design avoided explicit grouping of answer rows.
The rework deliberately gives that up: every encrypted blob contains a whole
submission. Question identities and values remain encrypted, but an observer
can track the same submission row across writes.

Aggregate ciphertext length reveals information about the whole snapshot.
A revision reveals relative update progression, including gaps; it is not a
trusted timestamp or exact count of successful saves. Row/WAL activity and
network traffic can add timing information even without `updated_at`.

The save endpoint repeatedly receives unchanged plaintext along with changed
answers. Historical key separation does not protect those values from a
currently compromised ingestion process.

## JWT disclosure and correlation

The single JWT is signed, not encrypted. It contains the locator, hybrid public
key and complete answer definitions. Capturing it can associate a response row
with the survey's question identities and validation facts without decrypting
the protected locator in core. It also grants bearer write authority until
expiry.

Do not claim that removing HMAC addressing secrets makes issued locators secret
from participants or intermediaries processing credentials. `jti` and public
keys correlate requests even if they are never persisted in the response store.

Definitions may disclose survey structure or permitted options. Keep respondent
identity and answer values out of the JWT. Hybrid encryption of stored answers
does not encrypt the token or automatically upgrade JWT signatures or TLS.

## Database separation

Neither store contains a shared plaintext core session identifier joining the
two. Core keeps the locator sealed to the linkage public key; only `SK_link` opens it. Response rows
exclude identity, survey/question IDs, JWTs, public keys and fingerprints.

This separation protects a specific storage boundary, not complete anonymity.
Captured tokens, trace IDs, timing, aggregate lengths, shared access patterns
and batch reads can still disclose relationships. Accessible recovery keys and
both stores intentionally permit authorised reconstruction.

## Abandonment and retention

There is no participant resumption or restoration. New attempts leave old
snapshots behind until asynchronous retention/cleanup. State clearly which
abandoned or partial submissions are retained or included in results; absence
of resumption is not immediate deletion.

Cleanup waits for outstanding authority to expire, recovers locators, deletes
response rows and only then removes recovery material. Backups, replicas,
exports and WAL require separate retention rules. One current application row
does not mean only one historical ciphertext copy exists.

## Telemetry

Do not log JWTs, definition payloads, plaintext snapshots, private components,
linkage secrets, KMS plaintext or protected-material diagnostics. Treat locators,
question IDs, public-key fingerprints, revisions associated with locators and
JWT identifiers as correlation-sensitive.

Use aggregate error/outcome codes, supported format versions, bounded timings
and redacted audit facts. Review body capture, SQL bind tracing, reverse
proxies, frontend error reports, cleanup logs and export tools. Avoid credentials
in URLs.

The repository [README](../../../../backend/README.md#observability) documents export
without a universal privacy filter. Encryption after logging cannot protect
already captured plaintext; review the actual save-route instrumentation before
processing real responses.

## Remaining policy

Set abandoned/completed data retention, allowed plaintext exports, audit
retention and any padding policy. Enforced process isolation remains separate
from function-level roles in the initial monolith.
