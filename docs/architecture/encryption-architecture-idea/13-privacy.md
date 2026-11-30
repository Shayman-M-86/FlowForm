# 13. Privacy and information leakage

[Overview](README.md) · [Previous: performance](12-performance.md) · [Design decisions](design-decisions.md)

**Status: proposed disclosure model.** This architecture removes explicit
response-side session relationships while permitting defined correlation.

## What each observer can see

| Observer/source | Observable information |
| --- | --- |
| Participant | Own plaintext, JWT, public key, question UUIDs, validation facts, and signed locators |
| Save endpoint | Incoming plaintext and the same capability metadata, plus network/timing information |
| Core database | Identity/survey/session relationships, public keys, protected recovery material, lifecycle metadata |
| Response database | Opaque locators, ciphertext lengths, formats, access patterns, and any retained timestamps |
| Recovery operator | Authorised plaintext and reconstructed relationships within its permissions |
| Logs/traces/backups | Whatever those systems retain, including potentially cross-boundary metadata |

## Token retention and correlation

```mermaid
flowchart TD
    Capture["Retained credential bundle"] --> JWT["Session JWT<br/>Bundle jti + session public key"]
    Capture --> Segments["Question segments<br/>Question UUIDs + locators"]
    JWT --> Requests["Correlate requests<br/>from the same bundle"]
    Segments --> Addresses["Identify this bundle's<br/>authorised storage locations"]
    Addresses --> Rows["Associate observed response rows<br/>with those question UUIDs"]
    Metadata["Timing, lengths, access patterns"] -.-> Rows
```

This correlation needs retained tokens or observational metadata, not recovery
of the secret addressing key. Decrypting answer values still requires the
private-key recovery path.

The JWT's bundle identifier and session public key correlate requests from a
credential bundle. Question UUIDs can correlate the same survey question across
sessions. A retained collection of question segments reveals that collection's
answer locations and their question identities without revealing `K_address`.
Locators stay stable across edits and credential renewal for the same slot.

Consequently, “the addressing secret stays in core” does not imply that answer
locations are secret from the participant or a service that captures tokens.
Token signing provides integrity, not confidentiality. Transport remains TLS.

## Database separation

Neither proposed database contains a shared plaintext session identifier joining
the two. The separation is weakened if response rows retain tokens, session
public keys, key fingerprints, or bundle IDs; the response schema excludes them.

Ciphertext length, row timestamps, co-occurring writes, database connection
identity, shared trace IDs, and batch-read patterns can still expose grouping.
Core plus response plus accessible recovery keys intentionally supports full
authorised reconstruction. Database separation is therefore a specific storage
boundary, not a claim of complete anonymity or unlinkability.

## Telemetry and error handling

Do not record tokens, segment payloads, plaintext answers, private keys,
addressing secrets, or KMS plaintext in logs, traces, exception bodies, or request
capture. Treat locators, question UUIDs, public-key fingerprints, and bundle IDs
as correlation-sensitive even where they are not decryption secrets.

Use aggregate outcome/error codes, format versions, bounded timings, and
redacted audit records. Avoid body capture and token-bearing URLs. Review
database statement/bind tracing, reverse proxies, frontend error reporting, and
export tooling as part of the boundary.

The current repository documents observability without a universal privacy
filter in its [README](../../../README.md#observability). The new save route
must receive an explicit telemetry review before processing real answers;
encryption after logging cannot protect a plaintext already captured.

## Accepted exposure and open policy

The baseline accepts that participants know their own locators and that the
ingestion process observes their plaintext and correlatable requests. It also
accepts repeated-write and timing correlation within the response store.

Decide whether to retain update timestamps, how long clients retain capabilities,
whether encrypted exports can leave the recovery environment, and whether
padding is justified for answer-length leakage. Durable decryption audit and
retention requirements must be reconciled with minimising correlation metadata.
