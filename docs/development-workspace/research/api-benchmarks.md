---
title: "API benchmark history"
aliases: ["API benchmark history"]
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

# API benchmark history

> Historical measurements. Commands and results describe the recorded checkout. See [current performance tooling](../../project-knowledge/backend/implementation/api-performance.md).

Canonical summary of retained Codex/Claude reports, updated 25 December 2026.

**Headline:** the December 10 rewrite reduced a 50-answer sequential journey from **496 to 20 ms (24.4×)**, primarily by batching answers. The December 21 statement-reuse experiment improved full-flow throughput **706 → 889 HTTP requests/sec (+26%)**, or **235 → 296 journeys/sec**.

**December 25 update** — Current code delivered **2,013.1 HTTP requests/sec** and **671.0 journeys/sec**. That’s **+87.1%** versus a same-host rerun of run 14’s code. Mean journey p95 fell from **184.5 to 94.8 ms**.

Unless stated otherwise: 50-field surveys, local HTTP/PostgreSQL, real validation/encryption/durable commits, substituted external providers. December 8 experiments used one worker; December 10–24 used two workers, two API cores and 1 GiB. Request p95 and complete-journey p95 are different metrics. Percentiles averaged across windows are labelled **mean p95**. Concurrent clients are not active-user capacity. Gains from separate experiments must not be multiplied together.

## 1. December 8 — fewer identity/start statements

Combined entry/identity queries; 60 sequential samples per scenario, Python 3.14.10. Before (`../../.artifacts/submission-latency-baseline-final.json`) / after (`../../.artifacts/submission-latency-optimized-final.json`).

| Operation | Median ms, before → after | Core SQL, before → after |
|---|---:|---:|
| Public start, new browser | 8.12 → 7.64 | 6 → 3 |
| General-link start, new browser | 8.84 → 7.90 | 6 → 3 |
| Authenticated start, recognized browser | 11.20 → 8.68 | 7 → 3 |

## 2. December 8 — driver and connection checks (experiments)

Changed driver/read transaction/probe strategy; production settings unchanged. Sequential medians; 40 samples per entry scenario. [Full matrix](postgres-driver-pooling-research.md).

| Configuration | Resolve ms | Start ms | Save ms |
|---|---:|---:|---:|
| asyncpg + existing pre-ping | 3.33 | 7.63 | 5.20 |
| Psycopg + read-only autocommit + pre-ping | 2.58 | 7.51 | 4.82 |
| asyncpg + experimental probe + read-only autocommit | 2.54 | 7.24 | 4.78 |

## 3. December 8 — reusable snapshot SQL (experiments)

Changed statement construction/execution only. One worker, 24 concurrent saves; alternatives were test-only and later retired. First A/B used two 10-second runs per version; follow-up used eight-second windows. [A/B report](snapshot-sql-template-benchmark.md) / [follow-up report](snapshot-speedup-experiments.md).

| Experiment / implementation | Saves/sec | Mean p95 ms | Gain within experiment |
|---|---:|---:|---:|
| A/B: original | 382.1 | 126.1 | — |
| A/B: reusable ORM upsert | 407.6 | 97.8 | +6.7% |
| Follow-up: original | 376.2 | 119.9 | — |
| Follow-up: reusable ORM | 411.1 | 98.0 | +9.3% |
| Follow-up: reusable Core | 433.6 | 94.3 | +15.3% |
| Follow-up: fixed SQL through SQLAlchemy | 447.4 | 85.6 | +18.9% |
| Follow-up: fixed SQL + cheaper probe | 456.0 | 69.4 | +21.2% |

## 4. December 8 — sustained driver comparison (experiment)

Psycopg + read-only autocommit versus asyncpg. Highest confirmed level keeping p95 within 100 ms of each version's sequential baseline; ten-second confirmation, separate load process. Results (`../../.artifacts/sustainable-100ms-comparison.json`).

| Operation | Passing clients, before → after | Requests/sec, before → after | p95 ms, before → after |
|---|---:|---:|---:|
| Resolve | 24 → 24 | 515 → 485 | 81 → 96 |
| Save | 20 → 24 | 383 → 370 | 66 → 89 |

More passing save clients did **not** mean higher throughput; no throughput improvement demonstrated.

## 5. December 9 — lifecycle queries and export

Stopped unnecessary survey-document parsing, batched export queries and joined the completion key lookup. Sequential HTTP, permission cache enabled. Before (`../../.artifacts/api-latency-baseline-cache1.json`) / after (`../../.artifacts/api-latency-final.json`); Claude chat `89863f77-05e3-41b6-a408-be1cafbce778`.

| Operation | Median ms, before → after | SQL / tail latency change |
|---|---:|---:|
| Version list | 8.65 → 2.89 | Document parsing removed; p95 102.46 → 3.18 ms |
| Export 25, metadata | 31.71 → 10.01 | 26 → 4 |
| Export 25, decrypted | 84.74 → 28.35 | 72 → 5, across both databases |
| Complete submission | 7.22 → 6.77 | 3 → 2 |

## 6. December 10 — avoid revalidating decrypted results

Returned decoded stored snapshots directly; removed repeated Pydantic parsing and export conversions. Sequential HTTP, 60 samples. Source: Claude chat; original temporary reports no longer present, so these figures are chat-reported.

| Operation | Median ms, before → after | p95 ms, before → after |
|---|---:|---:|
| Read one decrypted submission | 8.53 → 7.71 | 9.47 → 8.35 |
| Export 25, decrypted | 26.08 → 21.23 | 31.32 → 26.08 |

## 7. December 10 — old API versus new API

Legacy `f145523` → new `3e2b12c`: synchronous → asynchronous workers and one-answer writes → whole snapshots. 60 sequential journeys; separate concurrency ramp. Original report (`../../.artifacts/api-comparison-2026-12-10/report.md`).

| Measurement | Old API | New API |
|---|---:|---:|
| Resolve median ms | 4.71 | 7.43 |
| Start median ms | 9.49 | 6.78 |
| Save all 50 answers, median ms | 481.29 | 6.01 |
| Complete journey, median ms | 496.01 | 20.30 |
| Requests per journey | 52 | 3 |
| Last passing journey clients, pooled request p95 <200 ms | 32 | 48 |
| Journeys/sec at those respective client levels | 3.71 | 165.67 |

The new resolver did additional identity work. The journey improvement assumes batching all 50 answers; completion is excluded. Throughput above uses different passing client levels.

## 8. December 13 — respondent rework and concurrency rerun

Revision `4c17ecc` versus retained December 10 results: identity/token writes moved toward start. Same resource limits. Comparison (`../../.artifacts/api-concurrency-2026-12-13/results/comparison.json`).

| Measurement | December 10 | December 13 |
|---|---:|---:|
| Sequential journey median ms | 20.30 | 13.10 |
| Full-flow HTTP requests/sec at 48 clients | 497–500 | 619–651 |
| Full-flow pooled request p95 ms at 48 clients | 171–175 | 133–178 |
| Passing clients: resolve / start / 50-answer save | 32 / 48 / 48 | 48 / 32 / 64 |
| Passing journey clients: pooled p95 / every endpoint p95 <200 ms | 48 / 32 | 48 / 32 |

## 9. December 13 — utilisation/configuration diagnostics

Same application revision; changed pools, health checks and CPU restriction. Short independent trials, mostly 48 clients. Both API cores saturated; configuration changes produced modest differences. Results (`../../.artifacts/api-utilisation-2026-12-13/results/summary.json`).

| Configuration | Full-flow HTTP requests/sec |
|---|---:|
| Existing, two baselines | 601–615 |
| Larger connection pools | 638 |
| Pre-ping disabled | 634 |
| Two-CPU affinity, quota removed | 618 |

## 10. December 21 — preconstruct the older resolve query (reverted)

Revision `b994c0c`: built four parameterized query shapes once, rather than per request. Two unprofiled 20-second windows, 48 clients. This experiment was subsequently reverted. Comparison (`../../.artifacts/reusable-link-resolution-2026-12-21/comparison.json`).

| Measurement | Before | After |
|---|---:|---:|
| Resolve requests/sec | 573 | 1,201 |
| Pooled request p95 ms | 206.7 | 45.4 |
| Estimated CPU ms/request | 3.49 | 1.66 |

## 11. December 21 — reworked identity baseline

Revision `582c48e`: simpler resolve query with partial preconstruction. Two unprofiled 20-second windows, 48 clients; separately profiled. This is a new baseline, not a matched A/B against run 10. Results (`../../.artifacts/api-performance-identity-rework-2026-12-21-verified/baseline-results.json`).

| Operation | HTTP requests/sec | Pooled HTTP p95 ms |
|---|---:|---:|
| Resolve | 1,110 | 52.9 |
| Start | 658 | 98.9 |
| Save | 926 | 74.5 |
| Full flow | 782 | 92.7 |

Full flow: **261 journeys/sec**, complete-journey p95 **257.3 ms**.

## 12. December 21 — lambda statement experiment

Added `lambda_stmt()` to the simpler query from run 11. Two ten-second candidate windows; separate-run comparison. Caching worked, but the short benchmark established no performance benefit. Results (`../../.artifacts/api-performance-link-lambda-2026-12-21/comparison.json`).

| Measurement | Baseline | Lambda |
|---|---:|---:|
| Resolve requests/sec | 1,110 | 1,028 |
| Pooled request p95 ms | 52.9 | 60.8 |

Observed throughput **−7.4%**; this does not establish that lambda caching is inherently slower.

## 13. December 21 — statement reuse across repositories

Constructed complete parameterized statements at import time, replacing the lambda experiment. Two baseline and two candidate runs alternated; four unprofiled 15-second windows per version, 48 clients. Both temporary trees bootstrapped the same SQL schemas instead of migrations. [Recorded change](../../project-knowledge/backend/implementation/repository-statements.md#measured-effect) / raw runs (`../../.artifacts/stmt-preconstruction/`); Claude chat `49db51c5-2d77-4cb4-b96b-5883a3934bae`.

| Operation | HTTP requests/sec, before → after | Gain | Mean HTTP p95 ms, before → after |
|---|---:|---:|---:|
| Resolve | 976.5 → 1,161.2 | +18.9% | 57.6 → 51.2 |
| Start | 628.7 → 904.7 | +43.9% | 94.6 → 67.4 |
| Save | 867.7 → 989.5 | +14.0% | 79.4 → 69.3 |
| Full flow | 706.2 → 889.4 | +25.9% | 100.6 → 81.6 |

Full flow: **235.4 → 296.5 journeys/sec**; mean complete-journey p95 **267.0 → 217.3 ms**. Zero request errors. This matched baseline differs from run 11; use this pair for the statement-reuse gain.

## 14. December 24 — current-code final check

Revision `1ccb9996e083a51bb6e7f4ce28ab301799e31af6`; application tree clean, canonical report untracked. Same 48 clients, two workers/two cores/1 GiB, four load processes, 50 answers, Python 3.15.2 and PostgreSQL 17.10 with durable commits. Two unprofiled 20-second windows per operation; fresh databases initialized from the checked-in SQL schemas through a saved adapter. Summary (`../../.artifacts/api-performance-current-2026-12-24/baseline-results.json`) / HTML report (`../../.artifacts/api-performance-current-2026-12-24/report.html`).

| Operation | Mean HTTP requests/sec | Window range, requests/sec | Mean HTTP p95 ms | Throughput vs run 13 candidate |
|---|---:|---:|---:|---:|
| Resolve | 1,114 | 1,039–1,189 | 56.9 | −4.0% |
| Start | 802 | 749–854 | 80.3 | −11.4% |
| Save | 810 | 780–840 | 83.4 | −18.2% |
| Full flow | 713.5 | 670–757 | 102.7 | −19.8% |

Full flow: **237.8 journeys/sec** (windows **223.4–252.3**); mean complete-journey p95 **265.5 ms**. Every endpoint's individual journey p95 stayed below 200 ms in both windows; this fixed-load run does not establish a maximum concurrency. Both workers used approximately 99–100% of a core. **138,000 successful measured requests, zero errors, all 50 persisted answers recovered, no plaintext in ciphertext, no analysis warnings, disposable resources removed.**

Follow-up comparison of the retained Docker images found **identical executable Python code under `app/`** between both run 13 candidates and run 14; only comments differ. Installed dependency versions and the load/monitoring helpers also match. Run 13 averaged four 15-second windows with a separate allocation pass between baseline passes; run 14 averaged two 20-second windows without that pass. Historical DDL snapshots were not retained, so exact schema bytes cannot be verified. The throughput difference establishes a lower measured result, **not a slower application implementation**. Code/run comparison (`../../.artifacts/api-performance-current-2026-12-24/code-comparison.json`).

## 15. December 25 — native asyncpg and removal of explicit row locks

Current `36a6de6` ran first, then run 14’s `1ccb999` on the same host. Each used a fresh PostgreSQL 16.2 cluster, durable commits, Python 3.15.2, two API workers pinned to two cores, four load processes, 48 clients and 50 answers. Each value averages two unprofiled 20-second windows.

| Operation | Previous req/s | Current req/s | Change | Mean HTTP p95 ms, previous → current |
|---|---:|---:|---:|---:|
| Resolve | 1,392.6 | 3,249.5 | +133.3% | 48.0 → 20.9 |
| Start | 1,087.4 | 1,639.7 | +50.8% | 67.2 → 47.3 |
| Save | 1,111.6 | 1,856.2 | +67.0% | 72.1 → 37.0 |
| Full flow | 1,075.9 | 2,013.1 | +87.1% | 66.4 → 34.6 |

Full flow (resolve → start → save) rose from **358.6 to 671.0 journeys/sec**. Mean journey p95 fell **48.6%**, from **184.5 to 94.8 ms**. Both runs recovered all 50 answers and recorded zero errors across 537,907 timed requests (350,744 current).

Docker was unavailable. Local processes used CPU affinity without the previous 1 GiB container limit. The comparison measures both revisions here. It cannot isolate lock removal or establish a gain against historical Docker timings. Current results (`../../.artifacts/api-performance-native-2026-12-25/baseline-results.json`) · Control (`../../.artifacts/api-performance-control-2026-12-25/baseline-results.json`) · Lifecycle test (`../../.artifacts/api-performance-native-2026-12-25/latency.json`)

## 16. December 25 — snapshot replacement saves

Compared `36a6de6` with the working tree in control → optimized → optimized → control order. Each run used two unprofiled 20-second windows, 48 clients, 50 answers, two API workers on two cores and fresh local PostgreSQL 16.2 with durable commits. Only replacement saves were timed.

| Save path | Mean saves/sec | Window range | Mean HTTP p95 | API CPU/save |
|---|---:|---:|---:|---:|
| Previous | 2,191.2 | 2,168–2,217 | 29.2 ms | 0.906 ms |
| Optimized | 3,035.5 | 3,003–3,086 | 23.9 ms | 0.643 ms |

**+38.5% throughput** with one implicit upsert, no routine pool reset SQL after saves, single-pass JWT decoding with one key, and fewer intermediate objects during validation and canonical CBOR encoding. Zero errors across 418,518 timed saves. Every run verified recovery of 50 answers. Measurements (`../../.artifacts/save-opt-candidate/comparison.json`) · Lifecycle test (`../../.artifacts/save-opt-candidate/latency.json`)

## Comparison of all runs

| Run | Change | Main measured outcome | Interpretation |
|---|---|---|---|
| 1 · Dec 8 | Combined identity/start queries | Authenticated start 11.20 → 8.68 ms | 22.5% lower median |
| 2 · Dec 8 | Psycopg + read autocommit | Resolve 3.33 → 2.58 ms | 22.5% lower median; experimental |
| 3 · Dec 8 | Reusable upsert; later fixed SQL/probe | 382 → 408; 376 → 456 saves/sec | +6.7%; +21.2% in separate experiments |
| 4 · Dec 8 | Sustained driver comparison | Resolve 515 → 485; save 383 → 370 req/s | No throughput gain |
| 5 · Dec 9 | Document loading + export batching | Decrypted export 84.74 → 28.35 ms | 66.5% lower median |
| 6 · Dec 10 | Remove decrypted-result revalidation | Decrypted export 26.08 → 21.23 ms | 18.6% lower median; chat evidence |
| 7 · Dec 10 | Legacy → new API + answer batching | Journey 496.01 → 20.30 ms | 24.4× shorter; 52 → 3 requests |
| 8 · Dec 13 | Respondent rework | Journey 20.30 → 13.10 ms; 497–500 → 619–651 req/s | Historical comparison; same 48-client pooled threshold |
| 9 · Dec 13 | Pool/health-check/CPU diagnostics | Baseline 601–615; alternatives 618–638 req/s | Small differences in short trials |
| 10 · Dec 21 | Preconstruct older resolve query | 573 → 1,201 req/s | +110%; subsequently reverted |
| 11 · Dec 21 | Simpler identity/query baseline | 782 req/s; 261 journeys/sec | Baseline only |
| 12 · Dec 21 | Lambda on simpler resolve query | 1,110 → 1,028 req/s | −7.4% observed; no demonstrated benefit |
| 13 · Dec 21 | Statement reuse across repositories | 706 → 889 req/s; 235 → 296 journeys/sec | +25.9% in matched A/B |
| 14 · Dec 24 | Current-code final check | 713.5 req/s; 238 journeys/sec; HTTP mean p95 102.7 ms | −19.8% vs historical candidate; separate-run comparison |
| 15 · Dec 25 | Native asyncpg, conditional writes | 1,075.9 → 2,013.1 req/s · 358.6 → 671.0 journeys/sec | +87.1% vs same-host rerun of run 14 |
| 16 · Dec 25 | Snapshot save optimization | 2,191.2 → 3,035.5 saves/sec | +38.5% in paired runs, replacements only |

Evidence checked: local repository reports and `.artifacts`, Codex session transcripts, and Claude project transcripts/artifact references. Profiler samples, low-concurrency smoke checks and interrupted/incomplete runs are excluded from improvement claims. Local provider substitutes, changing endpoint responsibilities, Python versions and measurement methods prevent treating this history as one controlled cumulative speedup or a production capacity guarantee.
