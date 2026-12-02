# 11. Key lifecycle and recovery

[Overview](README.md) · [Previous: execution](10-execution-lifecycle.md) · [Next: performance](12-performance.md)

**Status: proposed operational requirements; rotation schedules, retention
periods, and recovery service levels remain open.**

## Independent version axes

Record immutable versions for survey keys, protocol profiles, and signing keys.
A survey key version holds both the survey encryption pair and the survey
linkage key; they rotate together but stay cryptographically independent, each
under its own KMS key. Rotating only one creates a new version that copies the
other's wrapped value unchanged. A protocol version names an immutable profile
in code covering addressing derivation, key-protection formats, answer formats,
and validation profiles. A “current key” selects material for new issuance;
historical recovery uses recorded versions.

## Rotation behaviour

Reprotecting a secret and replacing the secret have different storage effects:

```mermaid
flowchart TD
    Change{"What changes?"}
    Change -->|"Survey linkage protection key"| Rewrap["Open and reprotect<br/>the SAME session addressing secret"]
    Rewrap --> Stable["Locators stay the same<br/>Update core protection references"]
    Change -->|"Session addressing secret"| Replace["Generate a DIFFERENT addressing secret"]
    Replace --> Move["Every locator changes<br/>Move answers and reissue segments"]
```

| Material | New work | Existing data |
| --- | --- | --- |
| KMS root | Use configured root/policy | Retain decryption access or rewrap protected survey material |
| Survey encryption pair | New sessions select the new public key | Keep the old wrapped private key or explicitly rewrap session private keys to the new pair |
| Survey linkage protection key | New sessions use the new version | Keep the old wrapped key or decrypt/reprotect session addressing secrets |
| Session private encryption key | Preserve for that session | Replacement requires an explicit answer re-encryption and credential transition protocol |
| Session addressing secret | Preserve for that session | Replacement changes every locator and requires moving records |
| Signing key | New tokens use the new signer | Keep old public verification keys through the allowed validity/skew window unless intentionally revoking them |

Reprotecting the same `K_address` under a new survey linkage key preserves answer
locations. Re-encrypting the same session private key under a new survey public
key preserves answer decryptability and the public key already in credentials.
These migrations must also update context/version references atomically in core.

AWS KMS material rotation does not rotate application survey/session keys or
rewrite existing ciphertext. See [AWS KMS rotation behaviour](https://docs.aws.amazon.com/kms/latest/developerguide/rotate-keys.html).

## Revocation and deletion

```mermaid
flowchart TD
    Start["Begin session deletion"] --> Renewal["Stop credential renewal"]
    Renewal --> Gate{"Outstanding write capabilities<br/>expired or invalidated?"}
    Gate -->|"No"| Wait["Wait or apply selected write gate"]
    Wait --> Gate
    Gate -->|"Yes"| Derive["Retain recovery material<br/>Derive all expected locators"]
    Derive --> Delete["Delete response rows<br/>Retry partial failures"]
    Delete --> Confirm{"Required deletion complete?"}
    Confirm -->|"No"| Delete
    Confirm -->|"Yes"| Remove["Remove core recovery material<br/>Apply backup retention policy"]
```

This ordering keeps addresses recoverable until response deletion completes and
prevents valid outstanding capabilities from recreating the deleted rows.

Token revocation changes write authority; key destruction changes recoverability.
These are different operations. Deleting a core record does not withdraw a
previously issued capability. A valid outstanding token can recreate a deleted
response row unless saving is separately blocked or its validity has ended.

Before permanently deleting recovery material, complete any required ciphertext
deletion using the retained addressing secret and immutable question identities.
Preserve enough durable workflow state to retry partial failure without copying
plaintext locators into an unrestricted audit log.

Cryptographic erasure claims require accounting for backups, replicas, recovered
exports, process memory, retained private keys, and captured tokens. Deleting the
only `K_address` copy can make enumeration impossible while ciphertext persists.
Deleting the only session private-key copy can make answers unreadable while
their addresses remain discoverable from retained capabilities.

## Backup and disaster recovery

```mermaid
flowchart TD
    Core["Core backup<br/>Session + protected recovery material"] --> Restore["Recover historical answers"]
    Definition["Pinned definition backup<br/>Exact question UUIDs"] --> Restore
    Rows["Response backup<br/>Ciphertexts and encapsulations"] --> Restore
    KMS["Available KMS keys<br/>Permissions + contexts"] --> Restore
    Versions["Supported formats<br/>Historical store routing"] --> Restore
```

All five inputs are needed for full reconstruction; restoring ciphertexts alone
does not restore the relationships or decryption authority.

Recovery needs all of the following:

- Core session and ownership records, including protected secrets and version
  references.
- The retained published definition and its exact question/slot identities.
- Response rows and the historical logical-to-physical namespace mapping.
- KMS key availability, permissions, and the correct protection contexts.
- Compatible decoders, crypto profiles, and migration history.

Back up core and response stores under a documented consistency policy. Restore
tests must include sessions with zero answers, partial answers, cleared answers,
and data protected under retired versions. A response-only restore cannot
reconstruct session grouping; a core-only restore cannot recreate missing answers.

## Recovery after compromise

Identify whether the compromised material grants signing, linkage, decryption,
or storage access. Rotate the affected authority and decide whether existing
answers need relocation or re-encryption. Rewrapping a key does not undo exposure
of its plaintext, and rotating a recipient pair does not retroactively protect
captured ciphertext decryptable with a compromised old private key.

## Implementation readiness

Before implementation, select retention periods, rotation/usage limits,
session-start retry policy, incomplete-deletion recovery, signing-key rollout,
KMS access boundaries, and backup restoration objectives. Validate migration
formats on preserved test fixtures before retiring a decoder or key version.
