---
title: "Survey access and identity"
aliases: ["Survey access and identity"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2027-01-03
tags: [backend]
related_code: ["../../../../backend/app/features/respondent/services/resolution.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# Survey access and identity

The [respondent experience](../../product/respondent-access-and-continuity.md)
uses these access decisions. The [submission contract](submission-endpoints.md)
covers credentials, saves and completion.

## Survey visibility

Surveys have two visibility types:

| Visibility | Direct URL access | General links | Assigned links |
| --- | --- | --- | --- |
| `general` | Allowed | Allowed | Allowed |
| `link_only` | Unavailable | Allowed | Allowed |

The separate `private` visibility type is removed. Authentication requirements
belong to individual links. Alternative access routes are intentional and
controlled by the survey creator.

## Survey links

The URL is `/respond#<code>`. The fragment contains a random 22-character
code. Studio posts it as `invitation` for resolution and account association.
Both operations read the current link by code. Changing the assigned subject
or authentication requirement rotates the code in the same update. A link
without an expiry has no time limit.

Links have two types: general and assigned. Assignment and authentication are
independent properties:

```text
assigned_subject_id: SubjectId | None
require_authentication: bool
```

The link type is derived from whether an assigned subject is present; a
separate stored link-type field is unnecessary.

| Link | Assigned subject | Authentication required |
| --- | --- | --- |
| General | No | No |
| General authenticated | No | Yes |
| Assigned | Yes | No |
| Assigned authenticated | Yes | Yes |

Assignment identifies the project subject represented by participation through
the link. Authentication determines whether account identity is required to use
it.

## Subject resolution

A subject represents a participant within a project. An account can be
associated with a subject, a link can be assigned to a subject, and a submission
belongs to a subject.

| Access method | Subject resolution |
| --- | --- |
| General, authentication not required | Create a new subject. Ignore any logged-in account. |
| General, authentication required | Retrieve the account's existing project subject or create one associated with that account. |
| Assigned, authentication not required | Use the assigned subject. Ignore any logged-in account. |
| Assigned, authentication required | Use the assigned subject after verifying its existing account association. |

Direct URL access to a general survey follows the unauthenticated general rule.
Incidental login never associates participation with an account.

Resolution evaluates access and determines the subject action without changing
identity relationships. Start verifies the signed grant and its account binding, then
uses its pinned identifiers to create the subject if needed and insert the
session in one statement. Revoking a link or changing the survey after
resolution does not invalidate an unexpired grant. Referenced rows must
still exist. Creating a new account-associated
subject for authenticated general access is distinct from associating an
account with an existing assigned subject.

Browser recognition, recognition-token rotation and revocation, and automatic
browser-based subject reconciliation are removed.

## Explicit account association

An authenticated assigned link requires the account to be associated with the
assigned subject. When the subject has no account, resolution identifies that
account association is required. Association happens through a separate,
explicit operation using the current link code and the account's authentication
token.

1. The respondent opens the survey link and the client requests resolution.
2. The backend identifies that authentication is required and the assigned
   subject has no associated account.
3. The client directs the respondent to sign in or register as needed.
4. The client calls the account association endpoint with the authentication
   token and current link code.
5. The endpoint validates both credentials, verifies the intended recipient and
   atomically associates the account with the subject.
6. The client repeats the original link resolution request.

| Component | Responsibility |
| --- | --- |
| Current link code | Identifies the link and its current assignment in the database. |
| Authentication token | Establishes account identity. |
| Association endpoint | Establishes the relationship between account and subject. |
| Link resolution | Evaluates access using existing relationships. |

Possession of the link establishes invitation possession. Where the invitation
targets an email address, association verifies the account holder's control of
that address.

Association is idempotent when the same relationship already exists. Conflicting
associations are refused and handled outside survey access, without merging
subjects. This includes an account already associated with a different subject
in the project or an assigned subject associated with a different account.

Association does not create a submission session, increment completion counts
or consume the link. Association uses the same code as resolution.

## Link lifecycle and consumption

Access, start and completion are distinct events:

| Event | Meaning |
| --- | --- |
| Accessed | The link was successfully resolved. |
| Started | A submission session was created. |
| Completed | A submission successfully completed under the existing completion contract. |

| Behaviour | General link | Assigned link |
| --- | --- | --- |
| Multiple accesses before consumption | Allowed | Allowed |
| Multiple independent starts before consumption | Allowed | Allowed |
| Multiple successful completions | Allowed | Refused |
| Consumed on completion | No | Yes |

An assigned link permits one successful completion. Once consumed, it denies
new resolutions and completion by another session. An outstanding valid grant
can still start an attempt. The completion limit applies per link.

A respondent can open and start on a phone, then open and start independently on
a laptop. Completing on the laptop consumes the assigned link. The phone's
attempt can no longer complete. Answers are not transferred between sessions,
and no browser identity reconciliation occurs.

## Completion count and atomic enforcement

The only link usage statistic is:

```text
completion_count: int = 0
```

There are no access counts, start counts or last-access timestamps in this
design. Access and start remain lifecycle concepts without corresponding
analytics counters.

The link's completion count is nonnegative, and an assigned link cannot exceed
one completion:

```sql
CHECK (completion_count >= 0),
CHECK (assigned_subject_id IS NULL OR completion_count <= 1)
```

Completion atomically increments the link counter and marks the winning session
completed in the same core database transaction. Simultaneous attempts cannot
both successfully complete an assigned link. A repeated completion request for
the winning session returns its original successful result without incrementing
the counter again.

Core completion is coordinated with successful response persistence under the
existing completion contract across the separate core and response databases.
Answer saving continues using the existing signed submission credentials and
existing persistence enforcement. This change adds no core database lookup to
each answer save and introduces no additional answer-saving restrictions.

## Continuity and repeat participation

Anonymous general participation has no persistent identity guarantee.
Client-side completion tracking may discourage repeat participation as a
convenience; it does not establish identity or guarantee one submission per
person.

Continuity across surveys is intentional: use assigned links referencing the
same project subject, or require authentication to use the account's project
subject. Account association with an existing assigned subject remains the
explicit operation described above.

There is no session resumption. Each start creates an independent attempt.

Survey access does not merge existing subjects or select a canonical subject.
Self-referencing subjects are unnecessary for this access design. Any retained
participant-record merging capability is a separate feature rather than part
of respondent access.

## Responsibility boundaries

- Resolution evaluates access and determines the subject action.
- Account association explicitly establishes account ownership of an existing
  subject.
- Start creates an independent attempt and any required new subject.
- Completion records success and consumes an assigned link.

The common respondent path depends on explicit link assignment, explicit
authentication requirements and completion state. Implementation sequencing,
migration details and endpoint contracts will be established separately.
