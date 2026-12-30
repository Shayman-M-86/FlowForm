---
title: "Complexity baseline before declarative respondent policies"
aliases: ["Complexity baseline before declarative respondent policies"]
document_type: reference
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers: []
related_docs: ["Engineering research"]
---

# Complexity baseline before declarative respondent policies

> Historical baseline. Run `just flowcheck complexity` for current measurements.

- Commit: `3cb2fbd3875f2083d369169d05dec9bea77d09de`.
- Commit subject: Refactor subject resolution tests and enhance identity planning.
- Captured: 2026-12-12T17:21:19+11:00 (Australia/Sydney).
- The application working tree was clean before measurement. This report is a pre-implementation snapshot; subsequent changes are not included.
- FlowCheck static analysis only. No tests were run for this snapshot.

## Scope and totals

Semantic tokens are FlowCheck lexical semantic tokens, excluding layout, comments and docstrings; they are not an LLM tokenizer estimate. The measured scope is `app/`; FlowCheck does not include Rust, tests or this document in these application totals.

| Measurement | Baseline |
| --- | ---: |
| Application files | 189 |
| Semantic tokens | 64,883 |
| Functions measured by complexity | 535 |
| Internal Imports | 562 |
| Import Distance Total | 1,529 |
| Import Distance Max | 7 |
| Cross Domain Imports | 332 |
| Composition Distance Max | 10 |
| Cognitive Complexity | 587 |
| Redundant Operations | 0 |
| Architectural Violations | 0 |
| Potentially Unnecessary Abstractions | 0 |
| Suppressed diagnostics | 33 |

## Diagnostics

| Severity | Rule | Location | Finding |
| --- | --- | --- | --- |
| warning | FF-C-004 | `app/core/app.py:65` | This function is over its limit in some measurements. |
| warning | FF-C-007 | `app/features/submissions/routes.py:41` | This behaviour is over its limit in some measurements. |
| warning | FF-C-004 | `app/features/submissions/service.py:52` | This function is over its limit in some measurements. |

## Hotspots

A hotspot is the analyzer's configured multi-category classification. Being over a measurement limit does not necessarily make an item a hotspot.

| Kind | Measured | Hotspots | Actionable |
| --- | ---: | ---: | ---: |
| functions | 535 | 0 | 7 |
| behaviours | 84 | 0 | 8 |
| classes | 336 | 0 | 0 |
| files | 189 | 0 | 5 |

### Highest-load functions

| Function | Load | Cognitive | Shape | Tokens | Over limits |
| --- | ---: | ---: | ---: | ---: | --- |
| `app.features.respondent.services.sessions.SessionService.start` | 4.98 | 7 | 9 | 453 | reach, tokens |
| `app.models.schema.responses.from_row` | 4.67 | 1 | 0 | 73 | fan_in |
| `app.features.respondent.services.identity.plan_identity` | 4.42 | 13 | 1 | 268 | cognitive |
| `app.features.submissions.services.export.batch_snapshots` | 4.08 | 9 | 12 | 260 | reach |
| `app.features.surveys.services.compilation.compile_field` | 3.88 | 0 | 1 | 270 | conditions |
| `app.features.submissions.service.ResultService.export` | 3.81 | 7 | 8 | 207 | reach |
| `app.core.app.create_app` | 3.75 | 4 | 0 | 653 | fan_out, inputs |
| `app.features.respondent.services.snapshots.validate_answer` | 3.68 | 0 | 1 | 191 | conditions |
| `app.workers.submission_cleanup.cleanup_batch` | 3.68 | 2 | 15 | 190 | shape |
| `app.core.submission_cleanup.run` | 3.53 | 2 | 14 | 218 | shape, reach |
| `app.features.respondent.services.sessions.SessionService.complete` | 3.22 | 2 | 10 | 189 |  |
| `app.features.respondent.repositories.sessions.start_statement` | 3.09 | 3 | 1 | 306 | tokens |
| `app.features.surveys.services.versions.SurveyPublishService.publish_version` | 3.03 | 2 | 13 | 119 | reach |
| `app.features.submissions.services.export.answer_rows` | 3.02 | 9 | 1 | 212 |  |
| `app.api.guards.permissions.guard.PermissionGuard.__call__` | 2.95 | 8 | 8 | 303 | tokens |

## Respondent baseline

| File | Semantic tokens | Cognitive complexity | Functions | Imports | Cross-domain imports |
| --- | ---: | ---: | ---: | ---: | ---: |
| `app/features/respondent/repositories/sessions.py` | 1802 | 13 | 11 | 6 | 4 |
| `app/features/respondent/services/sessions.py` | 953 | 23 | 4 | 15 | 11 |
| `app/features/respondent/services/identity.py` | 925 | 54 | 8 | 6 | 4 |
| `app/features/respondent/repositories/resolution.py` | 922 | 8 | 7 | 3 | 2 |
| `app/features/respondent/services/resolution.py` | 804 | 10 | 6 | 13 | 9 |
| `app/features/respondent/routes.py` | 799 | 1 | 6 | 12 | 7 |
| `app/features/respondent/services/snapshots.py` | 603 | 9 | 4 | 11 | 9 |
| `app/features/respondent/schemas.py` | 560 | 2 | 5 | 7 | 7 |
| `app/capabilities/survey_access/tokens.py` | 301 | 1 | 1 | 3 | 1 |
| `app/features/respondent/errors.py` | 205 | 0 | 0 | 1 | 1 |
| `app/features/respondent/__init__.py` | 0 | 0 | 0 | 0 | 0 |
| `app/features/respondent/repositories/__init__.py` | 0 | 0 | 0 | 0 | 0 |
| `app/features/respondent/services/__init__.py` | 0 | 0 | 0 | 0 | 0 |

### Identity planning

| Measurement | Value |
| --- | ---: |
| cognitive | 13 |
| raw_cognitive | 13 |
| validation | 0 |
| raw_conditions | 1 |
| shape | 1 |
| concentration | 1.93 |
| overhead | 3 |
| conditions | 1 |
| reach | 2 |
| fan_out | 2 |
| fan_in | 1 |
| delegation | 0.48 |
| inputs | 8 |
| tokens | 268 |
| maintainability | 43.1 |

### Respondent behaviours

| Behaviour | Cognitive | Raw cognitive | Paths | Functions | Function score | Indirection |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `POST /respondent/links/resolve` | 40 | 68 | 16 | 23 | 16 | 2 |
| `POST /respondent/public-surveys/resolve` | 40 | 66 | 16 | 23 | 16 | 2 |
| `POST /respondent/submission-sessions` | 22 | 33 | 14 | 29 | 16 | 3 |
| `PUT /respondent/submission-sessions/current/snapshot` | 13 | 26 | 15 | 23 | 9 | 2 |
| `POST /respondent/submission-sessions/current/complete` | 11 | 20 | 4 | 19 | 13 | 4 |
| `GET /respondent/surveys` | 2 | 2 | 2 | 6 | 4 | 2 |

## Largest application files

| File | Semantic tokens | Cognitive complexity | Functions |
| --- | ---: | ---: | ---: |
| `app/features/respondent/repositories/sessions.py` | 1802 | 13 | 11 |
| `app/core/settings.py` | 1266 | 17 | 7 |
| `app/features/projects/repositories/roles.py` | 1259 | 8 | 17 |
| `app/features/account/repository.py` | 1148 | 3 | 13 |
| `app/features/subjects/repository.py` | 1111 | 13 | 12 |
| `app/features/surveys/services/links.py` | 1051 | 16 | 12 |
| `app/core/app.py` | 1035 | 4 | 1 |
| `app/api/errors.py` | 993 | 21 | 10 |
| `app/models/orm/survey.py` | 971 | 4 | 4 |
| `app/features/projects/repositories/members.py` | 958 | 8 | 11 |
| `app/features/respondent/services/sessions.py` | 953 | 23 | 4 |
| `app/models/orm/submission_session.py` | 945 | 1 | 0 |
| `app/features/respondent/services/identity.py` | 925 | 54 | 8 |
| `app/features/respondent/repositories/resolution.py` | 922 | 8 | 7 |
| `app/features/surveys/repositories/links.py` | 896 | 3 | 11 |

## Reproduction and limits

Run the following against the recorded commit. Local raw JSON reports are retained under `.artifacts/declarative-baseline-2026-12-12/`; the tables above preserve the baseline in this tracked Markdown document.

```sh
packages/flowcheck/bin/flowcheck --format json check
packages/flowcheck/bin/flowcheck --format json complexity
packages/flowcheck/bin/flowcheck --format json hotspots
packages/flowcheck/bin/flowcheck --format json --sort tokens files
packages/flowcheck/bin/flowcheck query tokens app --json --by-file --limit 1000
packages/flowcheck/bin/flowcheck query metrics app/features/respondent/services/identity.py --json
packages/flowcheck/bin/flowcheck query metrics app/features/respondent/services/resolution.py --json
packages/flowcheck/bin/flowcheck query metrics plan_identity --json
```

FlowCheck reports reachable behaviour through its inferred application graph. Unknown/library/native calls can make route views partial. Complexity, token totals and hotspot classifications measure different things; hiding branches in a shared evaluator can lower local complexity without eliminating the underlying business decisions. Compare shared infrastructure and all changed consumers together.

The policy-engine experiment was reverted. The original baseline above is retained; database assignment enforcement and independent integrity/error-handling fixes remain.
