# Respondent and submission latency

The opt-in test starts an isolated PostgreSQL container, creates independent core
and response databases, seeds a published survey and participant links, and runs
the real API under Uvicorn. A synchronous HTTP client calls it over loopback TCP.
The ordinary test suite skips it and does not start Docker.

For the measured phase breakdown, pool-check experiments, GC pauses and profiling
controls, see [the detailed timing analysis](submission-timing-analysis.md).
Driver comparisons and pool experiments are in
[the PostgreSQL driver/pooling research](postgres-driver-pooling-research.md).

```bash
FLOWFORM_RUN_SUBMISSION_LATENCY=1 uv run pytest -q -s --disable-warnings tests/test_submission_latency.py
```

The test prints a latency table and writes `.artifacts/submission-latency.json`.
Its generated Docker container and anonymous volumes are removed on exit. No
existing database URL or application `.env` database setting is used. The fixture
supports the Docker Desktop WSL CLI path when `docker` is absent from `PATH`.

## Scenarios and boundaries

The default survey has **50 fields**, mixing text, bounded integers and choices.
Each scenario has three unrecorded warmups and 20 recorded requests:

- Resolve general, private and authenticated links, with and without recognition.
- Verify authenticated invitations that are either account-bound or not yet
  bound, with and without a matching recognition token.
- Start from a public slug, general link, private invitation or authenticated
  invitation, with and without recognition.
- Save each attempt's full answer set, then replace it with a newer snapshot.

Verification cases have separate invitations from the resolution/start cases.
Recognition cases use live browser tokens for the arriving subject. Account
consolidation, cross-project/expired/revoked tokens and subject races are covered
by `tests/test_respondents_postgres.py`, rather than these common-path timings.

Timing starts before request serialization and ends after receiving the response
body. It includes HTTP, middleware, validation, signing/encryption, database work
and commit. Client response JSON decoding, Docker/database/schema creation,
seeding, API startup and persistence verification are outside the measurements.
The first start includes lazy survey-key creation after the core pool has already
served resolution and verification. First save is the response engine's first
SQL use; a native pool may already have physical connections open. These are
single samples, not isolated initialization benchmarks. This measures sequential
latency, not throughput under concurrent load.

Repositories, PostgreSQL transactions, JWTs and hybrid encryption are real.
Auth0's SDK boundary is substituted, including for authenticated-user cases.
KMS uses authenticated local AES-GCM wrapping with encryption-context checks.
**No AWS or Auth0 network latency is included.** Browser networking and TLS are
also outside the loopback test. Secure recognition cookies are supplied explicitly
in request headers because the local server uses HTTP.

The JSON includes raw samples, median, p95 (nearest rank), min/max, request and
response sizes, per-database SQL counts/cursor timings, transaction events, KMS
counts, package versions and the PostgreSQL version/image ID. It stores no
answers, credentials, cookies, key material or database credentials.

SQL counts come from SQLAlchemy cursor events, **not network packet captures**.
Driver preparation, pool health checks and transaction exchanges may add network
round trips. Their cost contributes to request latency. A data-modifying CTE is
one statement, even though it inserts into two tables. Subtracting cursor time
from HTTP latency does not isolate cryptography.

The test checks persisted invitation consumption and account binding, ensures
verification leaves invitations unconsumed, and decrypts the final committed
snapshot. Warm saves must execute one response upsert and commit, with no core
SQL or KMS calls. Equal-revision retries must return 409.

## Round-trip experiments, 8 December 2026

The original implementation is checkpointed at `e405174`. Three approaches were
measured incrementally:

1. Join the survey, published version, active response destination and active key
   in the start read. This removes two sequential SELECTs from every start.
2. Include assigned, account and browser identity in that read, then reconcile
   from the returned data. An initial version included all joins unconditionally;
   it added avoidable cost for new anonymous browsers. The retained version omits
   account/token joins when those credentials are absent. Verification reuses the
   same identity-query construction to combine its ownership/email reads.
3. Insert a new subject and its first recognition token using a data-modifying
   CTE. This removes another statement for new public/general participants. Both
   inserts remain in the caller's transaction and fail together.

Single-use invitation consumption remains a conditional UPDATE. Verification
that consolidates an existing account subject and has valid browser recognition
re-reads recognition after the merge, so reconciliation sees its own writes.
There is no new cache, resolution JWT, API contract or schema requirement.

The final comparison ran the same HTTP harness against the checkpoint in a
separate checkout and the optimized implementation: 50 fields, **60 samples per
scenario**, three warmups, PostgreSQL 17.10 and no simulated KMS delay.

| Scenario | Core SQL before → after | Median ms before → after |
| --- | --- | --- |
| Start public, new browser | 6 → 3 | 8.12 → 7.64 |
| Start public, recognized browser | 5 → 2 | 8.37 → 7.36 |
| Start general link, new browser | 6 → 3 | 8.84 → 7.90 |
| Start general link, recognized browser | 5 → 2 | 9.16 → 7.79 |
| Start private invitation, new browser | 7 → 4 | 10.18 → 9.19 |
| Start private invitation, recognized browser | 7 → 3 | 11.16 → 8.88 |
| Start authenticated invitation, new browser | 7 → 4 | 10.23 → 9.14 |
| Start authenticated invitation, recognized browser | 7 → 3 | 11.20 → 8.68 |
| Verify unbound account, new browser | 6 → 3 | 7.53 → 6.51 |
| Verify unbound account, recognized browser | 6 → 2 | 8.17 → 6.61 |
| Verify bound account, new browser | 3 → 2 | 5.73 → 5.69 |
| Verify bound account, recognized browser | 3 → 1 | 5.74 → 4.95 |

Resolution remains one SQL statement, with final medians of 3.43–3.48 ms. Saves
retain their independent one-statement path. Local median improvements do not
establish a production latency guarantee: some p95 values increased with machine
contention. SQL counts and local HTTP timings do not measure the benefit of
removing exchanges to a remotely hosted database.

Raw comparison reports are in the ignored `.artifacts/` directory:
`submission-latency-baseline-final.json` and
`submission-latency-optimized-final.json`. Intermediate experiment reports are
also retained there. Reproduce with `FLOWFORM_LATENCY_SAMPLES=60` and a distinct
`FLOWFORM_LATENCY_REPORT` for each checkout.

## Controls

| Environment variable | Default |
| --- | --- |
| `FLOWFORM_RUN_SUBMISSION_LATENCY` | Unset; set `1` to run |
| `FLOWFORM_LATENCY_FIELDS` | `50`; comma-separated sizes supported |
| `FLOWFORM_LATENCY_SAMPLES` | `20` per scenario |
| `FLOWFORM_LATENCY_WARMUP` | `3` per scenario |
| `FLOWFORM_LATENCY_KMS_DELAY_MS` | `0` per call |
| `FLOWFORM_LATENCY_POSTGRES_IMAGE` | `postgres:17` |
| `FLOWFORM_LATENCY_REPORT` | `.artifacts/submission-latency.json` |
| `FLOWFORM_DOCKER` | Auto-detected Docker executable |

An optional KMS delay models a chosen latency per call, not an AWS measurement.
Initial survey provisioning makes two encrypt calls and one decrypt call;
subsequent starts make one decrypt call. Saves make none. Docker must expose
published ports locally. PostgreSQL retains fsync and synchronous commit. Match
the image and machine/load when comparing runs; there are no hard latency
assertions that turn normal timing variation into correctness failures.
