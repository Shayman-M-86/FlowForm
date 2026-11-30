# 9. Component responsibilities

[Overview](README.md) · [Previous: data](08-data-architecture.md) · [Next: lifecycle](10-execution-lifecycle.md)

**Status: proposed responsibilities, initially hosted in the main API.**

## Access matrix

| Capability/resource | Core issuer | Save endpoint role | Authorised recovery |
| --- | --- | --- | --- |
| Read survey/session/identity core data | Yes | No | As required by result authorisation |
| Persist new session material in core | Yes | No | No for ordinary results |
| Sign submission credentials | Yes | No | No |
| Verify credentials using public keys | As needed | Yes | As needed |
| Survey private encryption key unwrap | Not required for ordinary session creation | No | Yes |
| Survey linkage key unwrap | Yes under the symmetric default | No | Yes |
| New session private key | Transient at generation | No | Recovered when authorised |
| Session addressing secret | Transient at generation | No | Recovered when authorised |
| Plaintext answer | Not required for session creation | Transient for current request | Yes when authorised |
| Response data reads | No for session creation | No application reads | Yes, by reconstructed locators |
| Response writes | No for session creation | Upsert at authenticated locator | Separate deletion/migration authority if granted |

## Issuer

Core authenticates access through the existing participant/link rules or their
future replacements, resolves the subject, selects a retained survey version,
creates protected session material, and issues the credential bundle. It owns
the correctness of signed addresses and validation constraints.

It uses public survey encryption material to protect new session private keys;
historical survey-private-key decryption is unnecessary for that operation.

## Answer save endpoint

Inside the main API, the route determines which authorisation path is used:

```mermaid
flowchart TD
    Request["Incoming API request"] --> Route{"Operation"}
    Route -->|"Start / renew / read results"| CoreAuth["Applicable identity and core permission checks"]
    CoreAuth --> CoreOperation["Issuer or recovery operation"]
    CoreOperation <--> Core[("Core database")]
    Route -->|"Save one answer"| SaveAuth["Dedicated submission-token verification"]
    SaveAuth --> Save["Local validation + public-key encryption"]
    Save --> Response[("Response ciphertext upsert")]
    Config["Configured verification keys<br/>Profiles + destination mapping"] -.-> SaveAuth
```

Shared hosting does not make core reads or staff permission checks prerequisites
for the save route. Role separation in this diagram is logical until enforced
by deployment boundaries.

The save endpoint owns only bounded parsing, token verification, question-local
validation, answer encryption, and a response upsert. Public verification keys,
protocol profiles, and destination mappings are startup/runtime configuration.
They do not require per-session state.

Within the monolith, give this route a dedicated submission-authorisation
boundary. The ordinary Auth0/permission guard path may perform core database
reads and must not run as an implicit prerequisite for saves. Avoid issuing
staff permission tokens, opening unused core transactions, or doing key
discovery on this path. Existing main-API permissions remain appropriate for
issuance and historical result access, subject to explicit product policy.

## Recovery and lifecycle operations

Recovery enforces current result access before unwrapping keys or returning
plaintext. The exact permission to decrypt/export is a product decision; it
must not be inferred merely from possession of a submission credential.

Completion, deletion, session renewal, rotation, and migration can be stateful.
They belong outside the save contract. Failure/retry handling must preserve
recoverability and avoid returning partial secret material.

## Repository placement

Follow the existing ownership rules in [Claude.md](../../../Claude.md): feature
routes and services coordinate API operations; reusable cryptographic operations
can live in `app/capabilities`; provider clients belong in `app/integrations`;
ORM mappings and migrations remain in their current database/model locations.
Do not introduce wrappers or a new service layer until actual consumers justify
them. These are placement guidelines, not a proposed implementation scaffold.

The term “worker” does not mean this HTTP handler must go under `app/workers`.
That package is for background workflows in the existing architecture.

## Deployment isolation

A function with no key parameters can still run in a process that holds KMS
credentials or signing authority elsewhere. The monolith initially provides
logical separation. Enforced compromise isolation requires separate process
identities, reduced database privileges, network rules, and absence of recovery
credentials in the deployed save service.

Background refresh of verification keys or routing configuration must not
quietly become a per-save database/network dependency. Define startup failure,
unknown-version rejection, and configuration rollout behaviour explicitly.
