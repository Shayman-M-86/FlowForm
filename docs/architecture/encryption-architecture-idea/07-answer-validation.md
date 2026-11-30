# 7. Answer validation

[Overview](README.md) · [Previous: authorisation](06-submission-authorisation.md) · [Next: data architecture](08-data-architecture.md)

**Status: local validation from authenticated constraints is baseline; the
compact constraint vocabulary is proposed.**

## Two validation boundaries

```mermaid
flowchart TD
    Request["Untrusted request"] --> Shape{"Pydantic request shape<br/>and size limits pass?"}
    Shape -->|"No"| Reject["Reject before storage"]
    Shape -->|"Yes"| Tokens{"Signatures and<br/>token binding pass?"}
    Tokens -->|"No"| Reject
    Tokens -->|"Yes"| Constraints["Read authenticated question constraints"]
    Constraints --> Answer{"Answer satisfies<br/>those constraints?"}
    Answer -->|"No"| Reject
    Answer -->|"Yes"| Encrypt["Encrypt validated answer"]
```

Use ordinary Pydantic models to validate the outer request shape, bounded token
representations, answer state, and supported answer-value forms. This is syntax
validation of untrusted input, not verification of the tokens' claims.

After [authorisation verification](06-submission-authorisation.md), apply the
question-specific constraints from the signed segment. A correctly typed JSON
number can still violate a question's minimum or step rule. Conversely, a signed
constraint does not prove that the supplied answer satisfies it.

Do not build arbitrary executable Pydantic models or evaluate expressions from
token contents. Use a small, versioned, typed constraint vocabulary with
bounded interpretation. Pydantic's documented strict validation is relevant to
input coercion; see [strict mode](https://docs.pydantic.dev/latest/concepts/strict_mode/).

## Proposed constraint profile

| Type | Signed constraints | Local checks |
| --- | --- | --- |
| Number | Numeric kind, lower/upper bounds, step and origin | Finite value, exact numeric rules, bounds and step |
| Text | Minimum/maximum length; an allowlisted format if needed | Defined length unit and format semantics |
| Boolean | Boolean type | Reject strings and numeric substitutes |
| Single choice | Allowed option identifiers | Exactly one allowed identifier |
| Multiple choice | Allowed identifiers, selection bounds | Membership, uniqueness, minimum/maximum count |
| Structured value | Fixed shape, allowed member identifiers, child constraints | Required fields, forbidden extras, bounded depth and collection size |
| Date/time | Defined representation, bounds, timezone policy | Parse under that profile and compare using specified semantics |

The exact answer families must be reconciled with the published survey document
and feature schemas before implementation. Tokens contain validation facts,
not the entire question's presentation schema. Large allowed-value lists still
produce large segments; compact representation does not eliminate their size.

## Precision and interpretation

Specify whether a numeric answer is an integer, a scaled decimal, or another
bounded representation. Do not rely on floating-point remainder for decimal
step checks. Define the step origin explicitly. Reject non-finite numbers and
boolean-as-integer coercion where the type is numeric.

Define string length as a particular unit, such as Unicode code points; define
normalisation policy if equivalent spellings matter. Matching, ranking, and
matrix types need explicit member identities and duplicate rules. Unsupported
types or constraint versions fail closed.

## Answer state and completeness

```mermaid
flowchart TD
    State{"Requested answer state"}
    State -->|"answered"| Value["Require a value<br/>Validate signed constraints"]
    State -->|"cleared"| Clear["Require no value<br/>Build clear-state payload"]
    Value --> Encrypt["Encrypt payload"]
    Clear --> Encrypt
    Encrypt --> Row["Replace the current row<br/>at the same locator"]
    Completion["Separate completion operation"] -.-> Required["Decides whether required<br/>answers are complete"]
```

`answered` requires a value satisfying the signed shape and constraints.
`cleared` carries no value and replaces the current row with an encrypted clear
state. Keeping a clear-state ciphertext preserves the same write-only save
contract and avoids confusing a clear with an unsaved or deleted answer.

Requiredness at completion is separate from autosave validation. A required
question can be temporarily unanswered or cleared while the participant edits.
Completion policy belongs to the trusted completion operation.

## Checks requiring more state

The endpoint can enforce only facts included in the verified segment and the
current answer. It cannot determine whether another question was answered,
whether a branch was reached, whether an option's live quota remains, or whether
a session was just completed.

Issuing segments for all questions grants write authority for all of them.
Hiding a question in the browser does not withdraw that authority. Dynamic
eligibility requires staged issuance or another trusted mechanism; cross-answer
checks require a separate operation with access to the relevant state.

## Open decisions

Freeze constraint labels, integer ranges, numeric precision, text semantics,
supported structured shapes, limits, and conformance vectors shared by the
issuer and save endpoint. Published validation facts must stay recoverable with
the pinned definition even when later application versions change their UI.
