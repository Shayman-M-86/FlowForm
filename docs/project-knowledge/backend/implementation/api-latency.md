---
title: "API latency"
aliases: ["API latency"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: ["../../../../backend/tests/test_api_latency.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# API latency

`tests/test_api_latency.py` measures the whole survey lifecycle over real HTTP
against a disposable Docker PostgreSQL. It is opt-in: the ordinary test suite
skips it and never starts Docker.

```bash
FLOWFORM_RUN_API_LATENCY=1 uv run pytest -q -s --disable-warnings tests/test_api_latency.py
```

It prints a table and writes `.artifacts/api-latency.json`. The container and its
volumes are removed on exit; no `.env` or existing database is used. If `docker`
is not on `PATH` (WSL without Docker Desktop integration), set `FLOWFORM_DOCKER`
to Docker Desktop's `docker.exe`.

## What it measures

One editor and its respondents walk the lifecycle, each step a scenario with
warmups and recorded samples:

1. Projects: create, list, get, permissions, members.
2. Surveys: create (link-only), list, get, update, permissions.
3. Versions: create, save a whole document, read it back, list, publish.
4. Links: create, list, read the url, update.
5. Respondents: resolve the link (from the url's invitation), start from the
   access token, save a snapshot (insert, then replace), complete.
6. Results: list sessions, read one decrypted response, export 25 sessions
   without and with decrypted answers; list subjects.

Each scenario records median, p95, min and max latency, core and response SQL
statements, transactions, response size, and the SQL text of one request. A
health request with no database gives the fixed HTTP cost.

Timing runs from building the request to receiving the body: HTTP, middleware,
validation, signing, encryption, database work and commit. Requests are
sequential: this is latency, not throughput. Repositories, transactions, JWTs and
hybrid encryption are real. KMS is local AES-GCM wrapping; Auth0 is the
`mock_user_auth` fixture. **No AWS, Auth0 or remote-database latency is
included**: every round trip measured here costs more against a hosted database.

The client sends back each permission token the API returns, as the frontend
should, so guarded editor requests use the cached grant. Results routes are
`fresh=true` and always check the database.

## Controls

| Environment variable | Default |
| --- | --- |
| `FLOWFORM_RUN_API_LATENCY` | Unset; set `1` to run |
| `FLOWFORM_API_LATENCY_SAMPLES` | `20` per scenario |
| `FLOWFORM_API_LATENCY_WARMUP` | `3` per scenario |
| `FLOWFORM_API_LATENCY_FIELDS` | `50` fields in the survey |
| `FLOWFORM_API_LATENCY_PERMISSION_CACHE` | `1`; `0` never sends permission tokens back |
| `FLOWFORM_API_LATENCY_PROFILE` | Unset; `1` adds a cProfile per scenario to the report (slower) |
| `FLOWFORM_API_LATENCY_REPORT` | `.artifacts/api-latency.json` |
| `FLOWFORM_API_LATENCY_POSTGRES_IMAGE` | `postgres:17` |
| `FLOWFORM_DOCKER` | Auto-detected Docker executable |

## Results, 9 December 2026

50 fields, 40 samples, 3 warmups, PostgreSQL 17 on Docker Desktop reached from
WSL 2. Fixed costs: **0.5 ms** for a request with no database, **about 2.8 ms**
with one transaction, and **about 2 ms** for each further transaction.

| Scenario | Before | After |
| --- | --- | --- |
| Version list | 8.65 ms, p95 102 ms | 2.89 ms, p95 3.2 ms |
| Version save content | 6.08 ms | 5.48 ms |
| Version publish | 6.74 ms | 6.07 ms |
| Export 25 sessions, metadata | 31.7 ms, 26 SQL | 10.0 ms, 4 SQL |
| Export 25 sessions, decrypted | 84.7 ms, 49 core + 23 response SQL | 28.4 ms, 4 + 1 SQL |
| Respondent complete | 7.22 ms, 3 core SQL | 6.77 ms, 2 core SQL |

The changes:

- **Survey documents load only where used.** `SurveyVersion.content` is deferred
  and raises if touched unloaded. Reading a version used to parse and validate
  its whole document even when the response never sent it: every version list,
  create, save, publish and archive. Publishing checks `content IS NOT NULL`
  without loading it.
- **Export reads per batch, not per session.** Each batch of 100 sessions is one
  joined read; each version's document is read, parsed and compiled once; the
  batch's encrypted responses are one read of the response database. Export
  used to read each session's material separately, and twice when decrypting.
- **Completion reads the session and its key together**, in the locking read.

Without the permission token sent back, every guarded editor request pays a
second transaction, about 2 ms locally. Reports: `.artifacts/api-latency-baseline-cache0.json`
and `-cache1.json` (before), `api-latency-final.json` (after), and
`api-latency-profile.json` (profiles).

## Earlier respondent-path work, 8 December 2026

Before this benchmark, a respondent-only harness (retired 10 December 2026;
see git history for `tests/test_submission_latency.py`) cut the round trips of
session start and account verification:

1. Start reads the survey, published version, response store and active key in
   one statement.
2. The same read includes assigned, account and browser identity, joining
   account and token tables only when those credentials are present.
3. A new subject and its first recognition token are inserted by one
   data-modifying CTE.

Start went from 5–7 core statements to 2–4 (medians 8.1–11.2 ms → 7.4–9.2 ms);
verification from 3–6 to 1–3. The driver, pooling, profiling and snapshot-SQL
studies of the same harness are in this folder; their results stand, but their
reproduction commands ran the retired harness.
