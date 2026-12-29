---
title: Local development
aliases: ["Local development"]
document_type: workflow
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-29
tags: [tooling, infrastructure]
related_code:
  - "../../../scripts/dev/start-dev-stack.sh"
  - "../../../scripts/secrets/fetch-dev-secrets.sh"
  - "../../../scripts/dev/hybrid-local/sample.py"
  - "../../../scripts/dev/test-local-api.sh"
  - "../../../frontend/package.json"
change_triggers:
  - "../../../infra/containers/runtime/development/compose/compose.yml"
  - "../../../infra/env/dev/"
  - "../../../scripts/dev/load-*-mock-data.sh"
related_docs: ["Engineering practices", "Local infrastructure", "Configuration and secrets", "Testing workflow"]
---

# Local development

Local development is the workstation workflow for running and changing the
backend, split PostgreSQL databases, Studio, and public site. It combines a
backend/database Compose project with separate frontend development servers.
Exact commands and secret-delivery details live with the scripts and
infrastructure pages that own them rather than being restated here.

```text
source + local configuration + runtime secrets
                    |
          +---------+---------+
          |                   |
          v                   v
 backend + databases    frontend dev servers
      in Compose         Studio / Public Site
          |                   |
          +---------+---------+
                    v
              local smoke checks
```

## Working model

Start with [Hybrid Local](../../../README.md#hybrid-local) for configuration
templates, prerequisites and the account bootstrap. The development Compose
project runs the Litestar API and separate core and response PostgreSQL
services. Run Studio and the public site as separate pnpm processes. Studio
serves the editor, preview and respondent routes. The public demo stores its
own browser-local draft.

## Inputs, state, and recovery

Use fresh API volumes. The PostgreSQL entry points load the two schema
snapshots from `backend/schema/` and the API seeds permissions before serving
requests. The local volume names isolate this schema from earlier development
databases. Stop the stack with `scripts/dev/stop-dev-stack.sh` and restart
with `scripts/dev/start-dev-stack.sh --keep-data`. A reset discards local
accounts, projects and submissions.

Keep generated database passwords and signing keys with the local volumes.
The fetch script copies them to tmpfs and reads the management credential from
the dev secrets profile. Login and permissions require the correct Auth0
audience and user claim. Publishing and submission require separate survey
and linkage KMS keys. A fresh local profile must use the UUID in the signed
access token.

## Validation boundary

Check Compose health and the API readiness endpoint. Use the local fixture
scripts to publish a sample and record a response, then review its answers in
Studio. Verify the authenticated builder, an invitation and a public URL in
separate browser sessions. Run `scripts/dev/test-local-api.sh` for tests
against disposable PostgreSQL. Use [[testing|Testing workflow]] for other
component checks. Assess deployment readiness separately.

## Related documents

- [[engineering-practices-index|Engineering practices]]
- [[local-infrastructure|Local infrastructure]]
- [[configuration|Configuration and secrets]]
- [[testing|Testing workflow]]
