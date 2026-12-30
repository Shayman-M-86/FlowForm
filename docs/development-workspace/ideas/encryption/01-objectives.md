---
title: "1. Architectural objectives"
aliases: ["1. Architectural objectives"]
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

# 1. Architectural objectives

> Design proposal. For implemented behaviour see [submission profile 1](../../../project-knowledge/backend/implementation/submission-profile-v1.md) and [the HTTP contract](../../../project-knowledge/backend/implementation/submission-endpoints.md).

[Overview](encryption-index.md) · [Next: threat model](02-threat-model.md)

**Status: revised design direction, not implemented.**

## Primary objective

Accept a complete submission snapshot using authenticated request authority,
local validation, hybrid public-key encryption and one conditional response
write. The save endpoint must not retrieve core session state, survey content,
historical answers or decryption keys.

Initially this responsibility belongs to the Litestar main API. Its contract
also permits later deployment with a separately restricted identity.

## Agreed constraints

- Use independent hybrid post-quantum survey and session encryption key pairs.
  X-Wing is preferred for both snapshot encryption and session-private-key
  protection; neither pure ML-KEM nor classical-only encryption is the target.

- Keep protected session private keys and protected random response locators
  in core, committed before returning usable credentials.

- Start a session without writing any response row.
- Issue one signed JWT containing authority, public encryption key, locator,
  destination, protocol and the survey's complete answer definitions.

- Send and encrypt the complete current answer set on every save.
- Store one current ciphertext row per submission.
- Accept a write only when its revision is strictly greater than the stored
  revision. Revision gaps are allowed; equal and lower revisions are errors.

- Perform revision comparison atomically within the write, with no separate
  application read.

- Pin every session to an immutable survey definition and protocol.
- Require separate authorisation for historical plaintext results and exports.
- Provide no participant resumption or restoration. A new browser or restarted
  attempt starts a new independent session.

- Clean up abandoned sessions using background workflows that retain recovery
  material until response deletion is complete.

## Acceptance criteria

| Property | Evidence needed |
| --- | --- |
| Session-independent saves | A cold-save trace has no core reads, KMS calls or historical key/answer retrieval |
| Hybrid hierarchy | Both snapshot encryption and session-private-key wrapping use the selected hybrid construction |
| Correct authority | Reject wrong signatures, token types, purposes, audiences, expiry and unsupported profiles |
| Complete-snapshot validation | Reject unknown/duplicate question identities and invalid values using JWT definitions |
| Recoverability | Restore keys/locator from core and decrypt one response row after all processes restart |
| Context integrity | Changed locator, namespace, protocol or revision causes recovery authentication failure |
| Revision ordering | Concurrent writes preserve the highest accepted revision, including gaps and out-of-order delivery |
| Rejected retries | Equal/lower revisions change neither payload nor revision and return an error |
| Independent recovery | Historical formats and key versions remain readable |
| Cleanup safety | Expired abandoned sessions can be deleted without destroying their only locator first |
| Bounded processing | Enforce JWT, definition, snapshot, collection and numeric limits before expensive work |

## Limits

The design does not promise participant resumption, multiple-browser merging,
exactly-once acknowledgements, immediate per-session revocation or immediate
closure after completion. It does not conceal the fact that a response row
contains one submission, authenticate a database writer through HPKE alone, or
detect malicious database rollback.

Set survey-size, throughput and latency limits from measurement. Replacing
individual-answer saves with snapshots changes request, validation and database
write costs; reduced stored encapsulations do not establish faster saves.
