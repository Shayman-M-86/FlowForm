---
title: Identity and authentication
aliases: ["Identity and authentication"]
document_type: domain
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [security]
related_code:
  - "../../../backend/app/api/middleware/authentication.py"
  - "../../../backend/app/features/account/services/account.py"
  - "../../../backend/app/models/orm/user.py"
  - "../../../backend/tests/test_authorization.py"
  - "../../../frontend/apps/studio-app/src/auth/passwordManagement.ts"
  - "../../../frontend/apps/studio-app/src/pages/AccountSettingsPage.tsx"
related_docs:
  - "Security knowledge"
  - "Security model"
  - "Trust boundaries"
---

# Identity and authentication

The Auth0 Post-Login Action provisions a user through `POST /api/v1/users/provision` with a machine token and emits the FlowForm user UUID in the signed access token. Configure the Action and the API with the same audience, issuer, user ID claim and provisioning client ID. A fresh database requires provisioning into that database. Studio obtains an access token for the API audience and bootstraps with `GET /api/v1/account/profile`. API guards enforce the caller's project and survey permissions. Permission tokens are checked against the user and resource. Optional respondent routes accept absent credentials and verify any supplied token. General links ignore incidental identity.

## Related documents

- [Implementation details](../backend/implementation/authentication.md)

- [[security-index|Security knowledge]]
- [[security-model|Security model]]
- [[trust-boundaries|Trust boundaries]]
