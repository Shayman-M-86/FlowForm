---
title: Backend implementation documentation
aliases: ["Backend implementation documentation"]
document_type: overview
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers:
  - "../../../../backend/app/"
  - "../../../../backend/tests/"
related_docs:
  - "Backend knowledge"
  - "Testing workflow"
---

# Backend implementation documentation

This branch provides construction-level guidance for changing the Litestar
backend. Routes form the HTTP boundary; schemas define API and persistence
shapes; services coordinate use cases and authorization-aware work; repositories
encapsulate persistence; and core assembly owns settings, extensions, connection pools,
and failure handling. This arrangement is an observed convention, not an
automatically enforced import rule.

The implementation documents focus on where a change belongs, how configuration
is introduced, and how a feature crosses route, schema, service, repository,
and contract boundaries. Product behaviour belongs in the parent backend domain
pages; generated API artifacts belong to reference/generated documentation.

```text
HTTP request
    |
 route + API schema
    |
 service / domain policy
    |
 repository
    |
 asyncpg connection
    |
 core or response store
```

## Guides

- [[code-organization|Backend code organization]]
- [[feature-slices|Backend feature slices]]
- [[backend-configuration-patterns|Backend configuration patterns]]

## Backend implementation references

- [API latency](api-latency.md)
- [Authentication: zero-bootstrap](authentication.md)
- [FlowForm Codebase Map](codebase-map.md)
- [Immutable submission profile 1](submission-profile-v1.md)
- [Repository statements: explicit preconstruction](repository-statements.md)
- [Reusable API performance and profiling](api-performance.md)
- [Submission sessions, snapshots and results](submission-endpoints.md)
- [Survey access and identity](survey-access-and-identity.md)

## Related documents

- [[backend-index|Backend knowledge]]
- [[code-organization|Backend code organization]]
- [[feature-slices|Backend feature slices]]
