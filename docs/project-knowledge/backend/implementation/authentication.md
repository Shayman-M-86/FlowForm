---
title: "Authentication: zero-bootstrap"
aliases: ["Authentication: zero-bootstrap"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: ["../../../../backend/app/api/middleware/authentication.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# Authentication: zero-bootstrap

FlowForm resolves a user's identity while Auth0 signs them in, not while the
API handles a request. Every user access token already carries the FlowForm
user UUID, so:

- the frontend makes no bootstrap request after sign-in;
- no request translates an Auth0 identifier into a FlowForm user, whether
  through the database or a cache;
- FlowForm still decides user identifiers; Auth0 only remembers them.

## Flow

```mermaid
sequenceDiagram
    participant Browser
    participant Auth0 as Auth0 Post-Login Action
    participant API as FlowForm API
    participant DB as Core database

    Browser->>Auth0: sign in
    alt first sign-in (no app_metadata.user_id)
        Auth0->>Auth0: client-credentials token (cached)
        Auth0->>API: POST /api/v1/users/provision
        API->>DB: INSERT ... ON CONFLICT (auth0_user_id) DO NOTHING
        API-->>Auth0: { user_id }
        Auth0->>Auth0: app_metadata.user_id = user_id
    end
    Auth0-->>Browser: access token with user_id claim
    Browser->>API: request with access token
    API->>API: verify token, read user_id claim
```

1. **Post-Login Action** (`infra/auth0/actions/provision-user.js`). On every
   sign-in and refresh-token exchange it reads `app_metadata.user_id`. Only
   when that is missing does it call FlowForm to provision the user, then it
   saves the result in `app_metadata`.
2. **Provisioning** (`POST /api/v1/users/provision`, `app/features/account/`). It
   creates the user, or finds the existing one by `auth0_user_id`, and returns
   its UUID. It is idempotent: a retried Action or concurrent first sign-ins
   produce one row. An existing row is not updated.
3. **Custom claim.** The Action adds `https://flow-form.com.au/user_id` to the
   access token. The API reads the claim name from
   `FLOWFORM_AUTH0_USER_ID_CLAIM`.
4. **Requests.** `Auth0AuthenticationMiddleware` verifies the token and puts
   the claim's UUID on `request.user`. The permission guard queries
   memberships by that UUID directly.

## Machine tokens

The Action authenticates to the provisioning endpoint with an Auth0
client-credentials token (`gty: client-credentials`), not a shared secret, so
the API verifies it with the same signature, issuer, audience and expiry
checks as any user token.

- The middleware gives a machine token no user (`request.user` is None).
  The permission guard refuses it (403).
- The machine client guard (`app/api/guards/machine.py`) admits only a machine token
  whose `azp` equals `FLOWFORM_AUTH0_PROVISIONING_CLIENT_ID` and whose `scope`
  includes the route's scope (`users:provision`). With no client configured,
  it refuses every request.

## Failure behaviour

| Situation | Result |
| --- | --- |
| User token without the claim, or a claim that is not a UUID | 401: the Action did not run, so fail closed |
| Provisioning fails during sign-in | The Action denies the sign-in with a retryable message |
| Auth0 unreachable for token verification | 503 |
| Machine token on a user route | 403 |
| User token on a service route | 403 |

## Auth0 setup

1. Add a Post-Login Action with the code in
   `infra/auth0/actions/provision-user.js`, add it to the Login flow, and set
   the secrets listed at the top of that file.
2. Create a machine-to-machine application for the Action. Authorise it for
   the FlowForm API with only the `users:provision` permission (define that
   permission on the API first).
3. Set `FLOWFORM_AUTH0_PROVISIONING_CLIENT_ID` to that application's client ID.

Accounts require an email in Auth0, so provisioning can rely on one.

## Optional respondent authentication

`POST /api/v1/respondent/links/resolve` declares `optional_auth`: with no Authorization
header the caller is anonymous. A supplied header still undergoes all normal
token checks; invalid credentials return 401 and provider outages return 503.
`require_optional_user` refuses machine tokens. Authenticated links additionally
require the signed-in account to match the assigned subject. The separate
`POST /api/v1/respondent/links/associate` requires a user and explicitly associates an eligible assigned subject. Unauthenticated links ignore incidental login. The machine-only provisioning route is omitted from OpenAPI.

## Management API

Account operations and the invitee's invitation workflows (`app/features/account/`)
call the Auth0 Management API through
`app/integrations/auth0/management.py`. That is outbound and separate from
token verification: its own machine-to-machine token, with the Management API
as audience.

1. Create a machine-to-machine application for FlowForm's API server (not the
   Action's provisioning client). Authorise it for the **Auth0 Management API**
   with `read:users`, `update:users`, `delete:users`, `create:user_tickets` and
   `delete:guardian_enrollments`.
2. Set `FLOWFORM_AUTH0_MGMT_ID` and `FLOWFORM_AUTH0_MGMT_SECRET` (or the
   `FLOWFORM_AUTH0_MGMT_SECRET` Docker secret file). Unset, account operations
   answer 503 and the invitation inbox works only for users FlowForm already
   records as verified.
3. If `FLOWFORM_AUTH0_DOMAIN` is a custom domain, set
   `FLOWFORM_AUTH0_MGMT_DOMAIN` to the canonical tenant domain
   (`tenant.region.auth0.com`), whose Management API audience is
   `https://{tenant domain}/api/v2/`.

The client fetches nothing at startup, so bad credentials surface on the first
account operation (500, logged as refused credentials or scopes).

## Operational notes

- **Deleting a user** outside `DELETE /api/v1/account` (which deletes the Auth0
  identity too) must also clear `app_metadata.user_id` in Auth0.
  Otherwise their next tokens carry a UUID with no row: permission lookups
  deny everything and foreign keys to `users` fail. The same applies after
  resetting a development database.
- **Rollout:** access tokens issued before the Action existed have no claim
  and get 401 until the user signs in again or the token is refreshed.
- **Email changes** made through `POST /api/v1/account/change-email` change both
  sides. Changes made directly in Auth0 are not copied to FlowForm:
  provisioning only creates users. Until then, Auth0's verification of the
  other address confirms nothing for FlowForm's.
