---
title: Continuous integration
aliases: ["Continuous integration"]
document_type: workflow
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [ci-cd]
related_code:
  - "../../../.github/workflows/ci.yml"
  - "../../../backend/scripts/run_backend_security.sh"
  - "../../../backend/scripts/run-tests.sh"
  - "../../../scripts/ci/sync-openapi.sh"
change_triggers:
  - "../../../tools/docs/"
related_docs: ["Engineering practices", "Testing workflow", "CI/CD implementation", "CI workflows"]
---

# Continuous integration

Continuous integration is the repository's automated validation workflow. It
checks a proposed or pushed change through documentation, backend, frontend,
contract, and infrastructure jobs. Deployment is separate; a CI definition is
not evidence that a particular commit was validated or released.

```text
push / pull request
        |
        v
documentation + changed-path classification
        |
        +--> backend checks
        +--> frontend checks
        +--> contract drift
        +--> infrastructure checks
        |
        v
validation evidence (not deployment)
```

## Lifecycle

Pushes and pull requests targeting `main` and `staging` run documentation checks
and classify changed paths. Editing the CI workflow selects every job. Backend
security gates selected backend quality, Python tests, contract verification
and CDK jobs. Backend quality covers lint, types and database snapshots.
The test job shares Python setup for cache and performance tests and starts
PostgreSQL only for the application suite.

Auth0 and container checks run independently of CDK. Relevant staging pushes
also run a template-only CDK diff. Frontend security gates selected Studio and
Public Site checks. FlowCheck remains local.

## Evidence and boundaries

`.github/workflows/ci.yml` defines the executable job graph. Scripts beside
each implementation own individual checks. The workflow can produce logs,
coverage, and diff output but does not itself publish an application or deploy
CDK stacks. Path-selected jobs can be skipped; a skip proves neither correctness
nor absence of drift. Hosted services, secrets, Docker startup, and cloud access
must be confirmed in an actual Actions run.

## Local correspondence

Use [[testing|Testing workflow]] to choose checks for a changed ownership
boundary. Repository entry points include backend security/tests, OpenAPI
contract checking, frontend package scripts, CDK checks, and Docsys validation.
Their local success is not a hosted-CI result.

## Related documents

- [[engineering-practices-index|Engineering practices]]
- [[testing|Testing workflow]]
- [[ci-cd-implementation|CI/CD implementation]]
- [[ci-workflows|CI workflows]]
