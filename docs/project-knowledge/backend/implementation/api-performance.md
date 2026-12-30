---
title: "Reusable API performance and profiling"
aliases: ["Reusable API performance and profiling"]
document_type: implementation
status: draft
authority: canonical
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: ["../../../../tools/api-performance/api_performance/runner.py"]
change_triggers: []
related_docs: ["Backend implementation documentation"]
---

# Reusable API performance and profiling

Run the current checkout in isolated Docker containers, measure the respondent
paths over real HTTP and write an offline HTML report. Profiling is opt-in.

```sh
just profile-api load
```

The command prints its new output directory under `backend/.artifacts/`. Open its
`report.html`; the directory also contains `summary.json`, `measurements.csv`,
raw request timings, worker utilisation/GC/pool timelines and, with profiling enabled, sampler logs, raw binary profiles where
supported, collapsed stacks and flame graphs. The manifest
records the revision, dirty checkout state, exact image, Python build, worker
PIDs, resource limits, workload, and provider substitutions. The runtime image
is rebuilt using Docker's normal build cache on every run.
Benchmark helpers are copied into the output directory, hashed, and mounted
read-only. Editing the checkout during a run therefore cannot change later
helper processes or the source lines associated with those captures.

Defaults: two API workers, two API CPU cores, 1 GiB API memory, PostgreSQL 17
with two cores and 2 GiB, four load-generator processes, 48 concurrent clients,
50 short-text answers of 64 characters, and 15 measured seconds per stage.
Clients continuously wait for one response before sending the next request.
The script measures resolve, isolated start, replacement snapshot save, and the
complete resolve → start → save journey. Isolated starts reuse one resolved
access token per client; full journeys resolve afresh. Setup/warmup are excluded
from request statistics. Throughput includes draining already-started requests.

These are tested workload measurements, not active-user counts or open-arrival
capacity. The three-request journey's requests/sec and journeys/sec are distinct.
Failures are recorded and make the command fail; they never count as successful
throughput. The sequential lifecycle benchmark is documented in
[API latency](api-latency.md).

## Keep profiling separate from capacity

Use `--operations resolve` to isolate link resolution or select multiple
operations with a comma-separated list. Use `--survey mixed` to match the
latency benchmark’s field mix. `--survey text` is the load default.

By default only the two baseline passes run. Add `--profile` for steps 2 and
3 or `--allocations` for step 4. These options are independent.

1. An unprofiled baseline for each operation, after warmup.
2. A Tachyon **blocking GIL-held** pass, one capture per actual API worker,
   focusing on execution holding the GIL.
3. A separate **blocking async-aware running-task** pass, reconstructing the
   active task's await ancestry without sampling all suspended tasks.
4. An optional Python allocation pass, if `--allocations` is supplied.
5. A second unprofiled baseline and an encrypted-persistence check when the workload saves snapshots.

Only the two baseline passes contribute to capacity comparisons. Lightweight
worker CPU, event-loop lag, GC, pool and driver timers remain enabled in every
pass. SQL/commit wall durations include event-loop scheduling and network waits;
they are not PostgreSQL server execution times. The report shows the observed
profiled-versus-baseline throughput difference without treating it as an exact
measurement of profiler overhead.

## Tachyon setup and integrity checks

The sampler and target use the **same runtime image and Python build**. A
dedicated sidecar shares only the API's PID namespace and output mount; it gets
`SYS_PTRACE` and an unrestricted seccomp policy for attachment. The API keeps its
normal CPU/memory limits. The sampler has a separate CPU allowance. Nothing
attaches to the Uvicorn supervisor or load-generator processes.

The default 100 Hz rate is intentionally modest. Both default modes freeze the
target for consistent snapshots. GIL-held samples omit GIL-releasing native
work; running-task samples describe wall-clock task activity, not CPU execution
time. The report labels their percentages separately. The GIL pass includes
synthetic `<native>` and `<GC>` frames; these do not resolve native C/Rust symbols.
Inclusive percentages overlap and must not be added together.

This setup follows the official
[Tachyon documentation](https://docs.python.org/3.15/library/profiling.sampling.html),
including its distinction between CPU and wall-clock modes and its recommendation
to freeze coroutine-heavy targets when inconsistent stacks occur. On the tested
Python 3.15.2 Linux build, combining CPU filtering with blocking yielded zero
retained stacks despite successful read attempts. Normal non-blocking CPU mode
works on a simple calibration workload but had many failed reads on this
coroutine-heavy application. The default frozen GIL and running-task modes both
capture the known uvloop CPU hotspot. **Successful sampler attempts are not the
same as retained stack samples.**

Before benchmarking, an automatic calibration validates the selected modes
against that known workload. Each capture is checked for nonempty retained
stacks, sufficient samples, malformed frames/counts, sampler errors, and worker
restarts. Failed captures remain visible as **rejected**; the command returns a
failure rather than quietly changing profiler or accepting empty data. Some
failed reads do not invalidate enough successfully captured samples: rates over
5% are prominently flagged for possible selection bias, and rates of 50% or more
are rejected. These are explicit harness quality thresholds, not Python's own
acceptance thresholds.

The GIL pass retains binary files and replays each into collapsed stacks and
HTML. The installed Tachyon CLI rejects `--binary` and `--native` together with
`--async-aware`; that pass retains its original collapsed capture and renders an
offline, zoomable chart from those same stacks. It never synthesises call paths
from flat function totals or resamples to generate a second view. Offline
analysis rechecks stack files rather than trusting an earlier success flag.

## Options and offline analysis

```sh
# Short validation run, including Python allocation diagnostics.
just profile-api load --seconds 5 --profile-seconds 5 --concurrency 8 --allocations

# Add simple HTTP/database controls and retain a named output directory.
just profile-api load --output .artifacts/perf-candidate \
  --operations http,select1,lookup,insert,resolve,start,save,journey

# Run baselines only, retaining the same lightweight utilisation monitoring.
just profile-api load --operations resolve

# Explicit alternative Tachyon modes. CPU uses non-blocking reads; wall freezes.
just profile-api load --profile --sampling-modes cpu,wall

# Regenerate reports without starting Docker or contacting services.
just profile-api analyse .artifacts/perf-candidate

# Compare baseline passes; different workload/resource settings are flagged.
just profile-api analyse .artifacts/perf-candidate --compare .artifacts/perf-baseline

# Recover resources after a hard interruption; selects only this run's labels.
just profile-api cleanup .artifacts/perf-candidate
```

Use `run --help` for workers, CPU/memory limits, fields, load processes,
durations, sampling modes/rate, PostgreSQL image, and Docker executable. Output directories
must be new: existing evidence is never overwritten. Docker is auto-detected,
including Docker Desktop's WSL CLI, or selected with `FLOWFORM_DOCKER`/`--docker`.

`--allocations` uses a separate `tracemalloc` window per worker. It reports traced
peak/current Python memory, retained allocation growth by traceback, and growth
remaining after an explicit collection. It has substantial overhead and does not
measure native allocations or every temporary allocation. Its results are
excluded from capacity figures; GC remains enabled throughout normal runs.

All databases, keys and invitations are generated for the run. Real application
validation, cryptography, repositories and durable commits execute; KMS is local
authenticated AES-GCM wrapping and anonymous requests do not call Auth0. No `.env`
or existing database is used, no ports are published, and the network is private.
Containers and volumes are removed on success/failure and ordinary termination;
`cleanup` handles a hard kill. Transient test credentials are deleted at exit.
Production provider, WAN/TLS and tracing costs are not measured.
