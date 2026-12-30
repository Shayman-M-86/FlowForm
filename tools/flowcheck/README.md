# flowcheck

FlowCheck analyses `backend/app/` statically. The [backend conventions](../../backend/CLAUDE.md)
describe the service boundary. Routes delegate to feature services, including
thin forwarding methods. Application-scoped services receive request-scoped
asyncpg connections as method arguments. The seed command and submission
cleanup entry point run outside HTTP. The analyser also recognises SQLAlchemy
in isolated test fixtures. This does not imply a runtime session dependency.

Use `just flowcheck query effects NAME` to trace reads, writes and transaction
ownership. Inspect evidence before suppressing a finding. For example, a repeated
grant lookup may be necessary after a write. Keep the check at that boundary
and document any exception locally. Review path exemptions in
`backend/pyproject.toml` and route guarantees in `src/flowcheck/system.toml`.

## FlowForm workspace

Run `just flowcheck query locate PermissionGuard` from the repository root. The
launcher selects this checkout's `backend/.venv` and synchronises it with uv
on first use. Source paths in reports are relative to `backend/`. The launcher
accepts both `app/` and `backend/app/` inputs. Use `just flowcheck diff --staged`
for the Git index, or `just flowcheck diff` for staged, unstaged and untracked
application changes. Choose a baseline containing the replacement API.

The [VS Code guide](../flowcheck-vscode/README.md) covers the extension and
the tasks available from the FlowForm workspace. Codex and Claude have optional
query suggestions for backend searches. The repository pre-commit hook runs
`just flowcheck diff --staged --providers none` for staged backend application
or analysis configuration changes. Run `just install-hooks`
once per clone to enable the repository hooks. The full architecture gate
runs with `bash backend/scripts/run-checks.sh architecture`.

Native PostgreSQL analysis follows static SQL, including shared constants,
joins and data-modifying CTEs. Verify dynamic SQL in the repository source.
An asyncpg statement commits atomically. Workflows with multiple writes need
a surrounding transaction.

## Run

From anywhere in the repository (see the install note below):

```sh
uv sync --locked --directory backend --group flowcheck
just flowcheck check                 # every finding in app/
just flowcheck check --full          # rebuild the persistent model and check from scratch
just flowcheck diff                  # only what this change introduces
just flowcheck diff --base main --format json
just flowcheck graph --format json   # semantic execution graph
just flowcheck visualize             # interactive diagram: flowcheck-graph.html
just flowcheck locality              # import distances by domain and chain
just flowcheck files                 # metrics for every file (--sort consumers, ...)
just flowcheck flow app/api/errors.py:90  # where a line's values come from, what decides it runs
just flowcheck complexity            # a score per behaviour and per function, by all it runs
just flowcheck hotspots              # every measurement side by side; spots high in many at once
just flowcheck dimensions app/integrations/observability.py  # why a function is complex, by cause
just flowcheck query -h               # questions about the code: where, who calls, how connected
just flowcheck suggest               # improvements worth considering (never failures)
just flowcheck suggest --category modernisation --confidence high
just flowcheck architecture          # declared rules and what they match
just flowcheck contracts             # reviewed security models
just flowcheck rules                 # the rule registry as a table
```

Run the examples with `just flowcheck` from any checkout directory.
Just uses uv and the backend virtual environment so providers see the API dependencies.

`visualize` writes one HTML page (choose the file with `--output`). Its
**Execution** view shows, per route, startup, lifespan hook or worker, the
functions that run, the libraries they call and the semantic events they
record, coloured by lifetime, with findings on the functions they belong to.
Its **Modules** view shows runtime imports coloured by layer, with import
cycles marked. Click a node for its location, contexts and findings. The page
loads Cytoscape.js from a CDN and embeds the analysis, so it opens directly
from disk in a browser (not in VS Code's preview).

`diff` compares the final working tree (staged, unstaged and relevant untracked
Python files) against HEAD or `--base`. `--base main` uses that commit's tree,
not an implicit merge base; ignored files are excluded. Use `--root
/absolute/path/to/FlowForm/backend` when running elsewhere.

When analysis is needed, Astroid, Grimp and Complexipy supply project facts.
Ruff, Pyrefly and Pyright run by default, in parallel, restricted to the
[provider allowlist](#provider-allowlist). An unchanged indexed check restores
the previous complete result without starting those tools again.
For focused investigation pass a subset such as `--providers pyrefly`, or
`--providers none` for flowcheck's own rules only.

Pyrefly and Pyright use the Python environment running flowcheck for both
snapshots, so install the API dependencies there. The Pyright distribution needs Node.js and
may download it when unavailable; after that, analysis needs no network access.
JSON output records the provider versions used.

## Persistent repository model

`just flowcheck check` maintains `.flowcheck/index.sqlite`, a local derived index
ignored by Git. The editor worker uses the same indexed check. It requires no
database server or additional background process. `diff` continues to analyse
its two isolated Git snapshots and never publishes either into the working
repository's index.

The analysis layer (`project.py` and semantic execution) supplies facts, the
repository model (`repository.py`) persists them, and the rule engine
(`engine.py`) evaluates or restores rule results. The index stores content
fingerprints, symbol locations and signatures, import and call relationships,
execution events/guarantees, complexity measurements, and findings. It stores
neither source-file copies nor serialized ASTs. Import labels and diagnostic
evidence are retained with their relationships/findings.

Each check fingerprints every application file independently of Git and
extracts file summaries only for changed/new inputs. Deleted and renamed
files remove their old symbols and findings. Updated relationships replace
the previous graph rather than accumulating obsolete edges. With unchanged
inputs, the complete report is restored without constructing a `Project`,
parsing application ASTs, evaluating rules, or launching providers.

Rules declare `inputs` and `scope` in their registry metadata. Audited local
syntax rules use `inputs=("source",), scope="file"`, so an edit reruns them
only for that file and retains findings elsewhere. Eight rules currently
have this contract: `FF-C-001`, `FF-C-008`–`010`, `FF-M-001`, `FF-M-101`,
`FF-M-104`, and `FF-M-105`. Other rules default to repository-wide invalidation.
Available input families are source, imports, symbols, execution, contracts,
complexity, and the entire repository. Unknown dependencies must retain the
conservative default; changing the subject type alone does not make a rule
local.

This is the file-level foundation. Repository-wide rules still construct the
current AST-backed project and derive shared execution facts after an edit.
The stored semantic fingerprint does **not** yet implement function-level
invalidation or stop propagation when an intermediate function's semantics
remain unchanged. That requires more rules to consume independently versioned
model facts. Cached reports never substitute an import-only neighbourhood for
the whole-project rules that need broader context.

The index also fingerprints analyzer implementation/registry contracts,
configuration, interpreter/search paths and installed package records, and
tracks dependency sources consulted by Astroid, hierarchy lookup and type
declarations. Changes invalidate the relevant revision. Different provider
and rule selections have separate completed reports. Raw rule reports are
cached before rule interactions and suppression policy are applied.

Publication is one SQLite transaction. Readers see the previous complete
revision until the next one commits; syntax errors, failed providers and
cancelled analyses roll back. Inputs are checked again before publication to
avoid blessing a result computed while files changed. Concurrent writers
serialize through SQLite. `check --full` bypasses cached facts/results and
rebuilds the index; it also recovers a damaged derived database. The test suite
compares incremental and full output across mutations and failure recovery.

JSON check output adds `repository_model` with changed/deleted file counts,
evaluated rules, evaluated file/repository units, reused results and whether
the completed report was restored. Findings, metrics and exit status preserve
the full-analysis contract. `--timings` includes index scanning, extraction,
restoration and publication; timings themselves are never cached.

The dependency design draws on [Salsa's input/output validation algorithm](https://salsa-rs.github.io/salsa/reference/algorithm.html)
and [mypy's fine-grained dependency tracking](https://mypy.readthedocs.io/en/stable/mypy_daemon.html).
Neither is a dependency. Grimp's own [file cache](https://grimp.readthedocs.io/en/stable/caching.html)
is not enabled: FlowCheck restores its import relationships from the single
SQLite revision instead of coordinating a second cache.

## Timing Flow Check

Add `--timings` to inspect how long Flow Check itself takes:

```sh
just flowcheck check --timings
just flowcheck diff --timings --format json > /tmp/flowcheck-timings.json
```

Text output appends stage and check tables, each sorted by total elapsed time,
with invocation counts and the slowest invocation. JSON adds a `timings` object
containing `total_seconds` and `measurements`; each measurement has `snapshot`,
`category`, `name`, `calls`, `total_seconds`, and `max_seconds`. Diff labels
snapshots `before` and `after`; a single analysis uses `current`. Timing is
opt-in and does not affect findings or exit codes.

Stages include project construction, semantic execution, shared facts, type-server
startup and uncached queries, provider execution and waiting, policy, and report
metrics. Checks are identified by rule ID and implementation function, and include
consuming their yielded findings. Timings use a monotonic wall clock, so they
include I/O and subprocess waits. They are **inclusive**: a check's first access
to a shared fact includes building it, and providers and type-server startup run
concurrently. Nested and concurrent measurements overlap and must not be summed
to calculate total runtime. The total covers report generation, excluding CLI
startup/imports and printing or serializing the finished report. These timings
measure the analyser; application functions are never executed or profiled.

Providers start while Flow Check parses the project. Each snapshot owns one set
of derived facts shared by rules and reports: graphs, failure models, hotspot
tables, expression analyses, structural profiles, and cognitive complexity.
`diff` analyses identical source/configuration snapshots once and marks the
reused analysis as `before / analysis.reused` in timing output. Changed snapshots
are still analysed independently.

Inheritance checks first follow unambiguous class declarations and import aliases
using lightweight dependency metadata. A proven negative avoids full dependency
inference; unknown bases, class factories, decorators and custom generic hooks
fall back to Astroid. This does not disable any rules or providers.

The editor uses `python -m flowcheck.worker --root ROOT --providers none`, an
internal JSON-lines protocol. Every request rebuilds application inputs and
discards application inference; dependency ASTs stay warm. The worker retires
after 20 requests or 60 idle seconds, and asks its client to restart when
configuration, implementation, interpreter, installed package metadata or cached
dependency source changes. Cancellation terminates the worker and its subprocess
group on POSIX. Ordinary CLI commands continue to exit after one report.

## Rules

<!-- flowcheck:rules:start -->
| Rule | Root cause | Detection | Applies to | Severity |
| --- | --- | --- | --- | --- |
| `FF-C-001` | — | A function nests 4 or more different execution mechanisms (loop, try, with, async with, branch, match) on one path | all of `app/` | Warning |
| `FF-C-002` | — | A function over in several independent signals: decisions, structure, coupling, delegation cost, fan-in, inputs or size (3 by default; related measurements count once, see `flowcheck hotspots`) | all of `app/` | Warning |
| `FF-C-003` | — | A file over in several independent signals: complexity, structure, functions, coupling, consumers or syntax tokens (3 by default; import measurements count once) | all of `app/` | Warning |
| `FF-C-004` | — | A function with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-002 reports those) | all of `app/` | Warning |
| `FF-C-005` | — | A file with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-003 reports those) | all of `app/` | Warning |
| `FF-C-006` | — | A behaviour (a route, a lifespan, handling a raised exception) over in several independent signals: implementation decisions and paths, navigation, delegation cost, written tables, domains, framework mechanisms, exception dispatch and wiring (3 by default) | all of `app/` | Warning |
| `FF-C-007` | — | A behaviour with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-006 reports those) | all of `app/` | Warning |
| `FF-C-008` | — | A nested function reads 3 or more of its definer's locals without receiving them, and is handed out of its definer (returned, passed or stored) to run later | all of `app/` | Warning |
| `FF-C-009` | — | A lambda containing a decision (conditional, comparison, boolean operator or comprehension) passed as an argument to an object being constructed | all of `app/` | Warning |
| `FF-C-010` | — | A function with 3 or more distinct roles: constructing objects, installing process-wide state, defining behaviour that runs later, owning a resource lifecycle | all of `app/` | Warning |
| `FF-C-011` | — | A class at or over its limit in several categories at once: inheritance depth, class coupling, methods, syntax tokens (3 by default) | all of `app/` | Warning |
| `FF-C-012` | — | A class with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-011 reports those) | all of `app/` | Warning |
| `FF-M-001` | — | A module imports `annotations` from `__future__`, which Python 3.14 makes unnecessary: annotations are evaluated lazily by default (PEP 649, PEP 749) | all of `app/` | Warning |
| `FF-M-101` | — | An if/elif chain of three or more mutually exclusive branches that each compare the same subject: against literals or constants (value patterns) or with isinstance (class patterns) | all of `app/` | Suggestion |
| `FF-M-102` | — | A dataclass without `slots=True`, without `frozen=True` although no code assigns its fields after construction, or with five or more fields and no `kw_only=True` | all of `app/` | Suggestion |
| `FF-M-103` | — | `asyncio.gather` (consider `asyncio.TaskGroup`) or `asyncio.wait_for` (consider `async with asyncio.timeout(...)`) | all of `app/` | Suggestion |
| `FF-M-104` | — | A loop over `range(0, len(items), size)` slicing `items[start:start + size]` | all of `app/` | Suggestion |
| `FF-M-105` | — | A method (not a staticmethod) annotated as returning its own class by name | all of `app/` | Suggestion |
| `FF-N-001` | — | A service or repository function whose parameters are not in the order session, acting user, resource ids, data (classified by annotation and the identities in system.toml) | all of `app/` | Warning |
| `FF-N-002` | — | A repository function that runs per call (a coroutine, or a helper one reaches) builds a SQLAlchemy statement or extends a module-level one, directly or through a helper in another module | `app/features/*/repository.py`, `app/features/*/repositories/**`, `app/repositories/**`, `app/api/**/repository.py` | Warning |
| `FF-R1-001` | R1 | Three or more unchanged forwarding functions in a resolved call chain; decorated functions and route entry points are excluded | all of `app/` | Warning |
| `FF-R1-002` | R1 | A small one-off value wrapper, or a same-module work helper whose reading cost remains at least 0.75 after accounting for executable syntax tokens, meaningful steps and reuse; framework callbacks and forwarding layers are excluded | `app/**`, not `app/core/**` | Warning |
| `FF-R2-001` | R2 | Known HTTP/database infrastructure constructors, or application services constructed by core, created inside feature business operations, capabilities, or workers. Models, errors and enums are values and never count | all of `app/` | Error |
| `FF-R2-002` | R2 | A core-constructed shared class stores a typed `AsyncSession` method parameter on itself | all of `app/` | Error |
| `FF-R2-003` | R2 | An application-owned object retains execution-scoped resources or context through calls, fields or container aliases | all of `app/` | Error for sessions/connections; warning for identity/authorization data |
| `FF-R2-004` | R2 | A cached provider retains an execution-scoped resource in its returned object graph | all of `app/` | Error |
| `FF-R2-005` | R2 | A worker-local `SharedKeyCache` is constructed outside a lifespan | all of `app/` | Error |
| `FF-R2-006` | R2 | A `finally` block releases two or more resources in sequence (shutdown, close, uninstrument, dispose, ...): if one release raises, the rest never run | all of `app/` | Warning |
| `FF-R2-007` | R2 | A resource acquired into a local name (an HTTP client, a session, a connection, an opened file) and released in the same function, where some path out of the function, normal or exceptional, skips every release (control-flow graph) | all of `app/` | Warning |
| `FF-R2-008` | R2 | An endpoint reaches a database write without a surrounding transaction or subsequent commit. Native PostgreSQL writes commit individually outside a transaction; SQLAlchemy session writes may be discarded | all of `app/` | Error |
| `FF-R3-001` | R3 | Capabilities import API/worker/HTTP mechanisms; integrations import API/features/workers; shared models import API/features/integrations/workers/HTTP mechanisms | all of `app/` | Error |
| `FF-R3-002` | R3 | Feature business logic calls permission resolution or verification in the existing API permission modules | `app/features/**`, not `app/features/*/routes.py`, not `app/features/*/routes/**` | Error |
| `FF-R3-003` | R3 | A repository commits an `AsyncSession`, annotated or inferred by the type server | all of `app/` | Error |
| `FF-R3-004` | R3 | Feature business logic constructs a recognized Litestar HTTP exception | `app/features/**`, not `app/features/*/routes.py`, not `app/features/*/routes/**` | Error |
| `FF-R3-005` | R3 | A mounted route guards request input and explicitly raises a generic built-in exception | `app/features/*/routes.py`, `app/features/*/routes/**` | Error |
| `FF-R3-006` | R3 | Runtime imports form a cycle between modules, or between two features | all of `app/` | Warning |
| `FF-R3-007` | R3 | A file in a feature package has none of the feature roles | all of `app/` | Error |
| `FF-R3-008` | R3 | A feature package lacks a routes module | all of `app/` | Error |
| `FF-R3-009` | R3 | A routes module defines a top-level function that is not a route handler | `app/features/*/routes.py`, `app/features/*/routes/**` | Error |
| `FF-R3-010` | R3 | A feature's routes module is imported by anything but the API router registry | all of `app/` | Error |
| `FF-R3-011` | R3 | A feature's schemas are imported from outside that feature | all of `app/` | Error |
| `FF-R3-012` | R3 | A file under app/ that matches none of the role patterns in architecture.toml, so no architectural rule can say where it belongs | all of `app/` | Warning |
| `FF-R3-013` | R3 | A mounted endpoint with no operation contract in system.toml, or a contract naming no mounted endpoint | all of `app/` | Warning |
| `FF-R3-014` | R3 | An endpoint whose handler (and everything it runs) reads or writes tables its contract does not declare, or does not perform an effect its contract declares | all of `app/` | Warning |
| `FF-R3-015` | R3 | A call passes a value with one declared identity (from its parameter or field annotation) to a parameter or field declared with another: a survey id where a project id is expected | all of `app/` | Error |
| `FF-R3-016` | R3 | An ORM column holds an identity that system.toml does not allow in that model's store (a person's id in the response database) | all of `app/` | Error |
| `FF-R3-017` | R3 | A route handler calls app code other than its own feature's service (module functions, or methods on an injected service instance) or a capability, constructs app classes other than schemas and errors, or performs a database operation or transaction itself | all of `app/` | Error |
| `FF-R3-018` | R3 | A class in a feature service module that does not subclass FeatureService with a dependency_key, or that create_app does not hold in a variable named after that key and pass to provide_services | all of `app/` | Error |
| `FF-R4-001` | R4 | A normalization, formatting, serialization or parsing helper discards a database/external-operation result, directly or through resolved local calls | all of `app/` | Warning |
| `FF-R4-002` | R4 | A function reads an input from interpreter or thread state (the active exception, the current frame, thread-locals, a copied context) instead of receiving it | all of `app/` | Warning |
| `FF-R5-001` | R5 | The same model guarantee reaches validation through all modeled invocations, including across calls | all of `app/` | Warning |
| `FF-R5-002` | R5 | A core permission lookup matches the guarded request's established subject/resource scope | all of `app/` | Warning |
| `FF-R5-004` | R5 | A mounted route declares a permission without an attached guard | all of `app/` | Error |
| `FF-R5-005` | R5 | A consumed path parameter lacks an effective Litestar path annotation, uses another source marker, or skips validation | `app/features/*/routes.py`, `app/features/*/routes/**` | Error |
| `FF-R5-006` | R5 | A mounted route reaches a database write (a repository write, flush or commit) without an authorization guard | all of `app/` | Warning |
| `FF-R5-007` | R5 | A failure callback compares its own status for an exception with an HTTP status, and Z3 finds an exception for which that status differs from the one Litestar responds with | all of `app/` | Warning |
| `FF-R5-008` | R5 | The exception logging hook leaves an exception whose response is a server error (5xx) unlogged, or logs one whose response is a client error at warning level or above, proven with Z3 over every modelled exception | all of `app/` | Warning |
| `FF-R5-009` | R5 | An endpoint whose contract requires a guarantee that nothing establishes before its work: no entry point running before the handler establishes it, and no call in the handler that every path passes does | all of `app/` | Error |
| `FF-R5-010` | R5 | An endpoint's response schema (nested schemas included) has a field whose identity is declared secret, or whose name is declared sensitive | all of `app/` | Error |
| `FF-R5-011` | R5 | An operation requires a guarantee that no operation declares it establishes and no existing function establishes (including a declared establisher that no longer exists) | all of `app/` | Warning |
| `FF-R6-001` | R6 | Equivalent repository retrieval repeats while its earlier result remains available, including across calls | all of `app/` | Warning |
| `FF-R6-002` | R6 | Two callbacks Litestar runs for the same raised exception (exception handler, problem-details map, exception logging hook) each pass the exception to the same app function | all of `app/` | Warning |
| `FF-R6-003` | R6 | A function calls the same side-effect-free app function twice with arguments built from the same values, on paths that both run | all of `app/` | Warning |
| `FF-R6-004` | R6 | Two functions, or the derivations of a result inside them, have the same value-provenance graph up to local names (Weisfeiler-Lehman hash; at least 12 points for a function, 10 for a slice) | all of `app/` | Warning |
| `FF-R6-005` | R6 | A condition tested again where every path to it has already tested the same condition, and nothing on any path in between assigns or mutates what it reads (control-flow graph) | all of `app/` | Warning |
| `FF-R7-001` | R7 | A locally constructed Pydantic model is dumped to a dictionary and fed into another model | all of `app/` | Warning |
| `FF-R7-002` | R7 | Equality saturation over a function's side-effect-free expressions finds an equivalent form at least 2 operations cheaper than the one written (tuple built to be indexed, double negation, identical branches, literal decisions, pure one-line helpers) | all of `app/` | Warning |
| `FF-R8-001` | R8 | A function no entry point (mounted route, guard, middleware, lifespan, app factory or tool entry module) can reach | all of `app/` | Warning |
| `FF-R8-002` | R8 | A call whose result is discarded, to a function with no side effects, so the call does nothing | all of `app/` | Warning |
| `FF-R8-003` | R8 | A callback Litestar runs for a raised exception tests the exception against a type Litestar already dispatches on (a registered handler or problem-details key, or HTTPException) | all of `app/` | Warning |
| `FF-R8-004` | R8 | A value assigned to a local that is read elsewhere in the function, but never read before it is replaced or the function ends | all of `app/` | Warning |
| `FF-R8-005` | R8 | An `if` in a function whose condition is built only from literals, so it always takes the same branch | all of `app/` | Warning |
| `FF-R8-006` | R8 | A branch in a failure callback that no exception Litestar routes to it can take, proven with Z3 (status codes included) | all of `app/` | Warning |
| `FF-R8-007` | R8 | A callback Litestar selects by the exception's class (an exception handler or problem-details converter) decides on the class again, through isinstance, an MRO walk or a class-keyed table, and returns different responses for the classes it receives | all of `app/` | Warning |
| `FF-R9-001` | R9 | At least three distinct adjacent repository reads use the same simple inputs, suggesting possible query consolidation | all of `app/` | Warning |
| `FF-S-001` | — | An inline suppression has no reason or names an unknown rule; it is not applied | all of `app/` | Warning |
| `FF-S-002` | — | An inline suppression no longer matches any finding | all of `app/` | Warning |
<!-- flowcheck:rules:end -->

### Provider allowlist

flowcheck does not lint or type check: `ruff check` and `pyrefly check` do that
on their own (see the root `pyproject.toml`). It consumes only these provider
diagnostics, each mapped to a root cause, and drops everything else the
providers print. Each kind of finding has one owner: Pyrefly reports what it
can, and Pyright runs only for the redundancy checks Pyrefly has no equivalent
for, with its own type checking switched off.

<!-- flowcheck:providers:start -->

| Rule | Root cause | Detection | Applies to | Severity |
| --- | --- | --- | --- | --- |
| `pyrefly/redundant-cast` | R5 | A `cast` to the type the value already has | all of `app/` | Warning |
| `pyrefly/unnecessary-type-conversion` | R7 | `str(x)` where `x` is a `str` | all of `app/` | Warning |
| `pyrefly/unreachable` | R8 | Code after an unconditional exit | all of `app/` | Warning |
| `pyrefly/unreachable-except-clause` | R8 | An `except` an earlier one covers | all of `app/` | Warning |
| `pyright/reportAssertAlwaysTrue` | R8 | An assertion that can never fail | all of `app/` | Warning |
| `pyright/reportUnnecessaryComparison` | R5 | A comparison that is always decided | all of `app/` | Warning |
| `pyright/reportUnnecessaryContains` | R5 | An `in` test that is always decided | all of `app/` | Warning |
| `pyright/reportUnnecessaryIsInstance` | R5 | An `isinstance` the type guarantees | all of `app/` | Warning |
| `ruff/C400` | R7 | Unnecessary generator passed to `list()` | all of `app/` | Warning |
| `ruff/C401` | R7 | Unnecessary generator passed to `set()` | all of `app/` | Warning |
| `ruff/C402` | R7 | Unnecessary generator passed to `dict()` | all of `app/` | Warning |
| `ruff/C403` | R7 | Unnecessary list comprehension passed to `set()` | all of `app/` | Warning |
| `ruff/C404` | R7 | Unnecessary list comprehension passed to `dict()` | all of `app/` | Warning |
| `ruff/C405` | R7 | Unnecessary list or tuple literal passed to `set()` | all of `app/` | Warning |
| `ruff/C406` | R7 | Unnecessary list or tuple literal passed to `dict()` | all of `app/` | Warning |
| `ruff/C408` | R7 | Unnecessary `dict()`, `list()` or `tuple()` call | all of `app/` | Warning |
| `ruff/C409` | R7 | Unnecessary literal passed to `tuple()` | all of `app/` | Warning |
| `ruff/C410` | R7 | Unnecessary literal passed to `list()` | all of `app/` | Warning |
| `ruff/C411` | R7 | Unnecessary `list()` around a list comprehension | all of `app/` | Warning |
| `ruff/C413` | R7 | Unnecessary `list()` or `reversed()` around `sorted()` | all of `app/` | Warning |
| `ruff/C414` | R7 | Unnecessary inner conversion inside another conversion | all of `app/` | Warning |
| `ruff/C415` | R7 | Unnecessary subscript reversal before an ordering call | all of `app/` | Warning |
| `ruff/C416` | R7 | Unnecessary comprehension that only copies its iterable | all of `app/` | Warning |
| `ruff/C417` | R7 | Unnecessary `map()` with a lambda | all of `app/` | Warning |
| `ruff/C418` | R7 | Unnecessary dict literal or comprehension in `dict()` | all of `app/` | Warning |
| `ruff/C419` | R7 | Unnecessary list comprehension in `any()` or `all()` | all of `app/` | Warning |
| `ruff/C420` | R7 | Unnecessary dict comprehension for a constant value | all of `app/` | Warning |
| `ruff/FURB132` | R8 | A membership check before `set.remove()`; use `discard()` | all of `app/` | Warning |
| `ruff/FURB136` | R8 | A conditional expression reimplementing `min()`/`max()` | all of `app/` | Warning |
| `ruff/FURB187` | R7 | A reversed copy assigned back instead of `reverse()` | all of `app/` | Warning |
| `ruff/FURB192` | R7 | A full `sorted()` only to take the min or max | all of `app/` | Warning |
| `ruff/PERF101` | R7 | An iterable cast to `list()` only to be iterated | all of `app/` | Warning |
| `ruff/PERF102` | R7 | `.items()` iterated when only keys or values are used | all of `app/` | Warning |
| `ruff/PERF402` | R7 | A list copied element by element in a loop | all of `app/` | Warning |
| `ruff/PIE790` | R8 | An unnecessary `pass` or `...` placeholder | all of `app/` | Warning |
| `ruff/PIE794` | R8 | A class field defined twice | all of `app/` | Warning |
| `ruff/PIE800` | R7 | An unnecessary `**` spread of a dict literal | all of `app/` | Warning |
| `ruff/PIE804` | R7 | Keyword arguments passed through an unnecessary dict | all of `app/` | Warning |
| `ruff/PIE807` | R8 | A lambda that reimplements a builtin such as `list` | all of `app/` | Warning |
| `ruff/PIE808` | R8 | An unnecessary `0` start passed to `range()` | all of `app/` | Warning |
| `ruff/RET501` | R8 | An explicit `return None` where nothing is returned | all of `app/` | Warning |
| `ruff/RET504` | R8 | A variable assigned only to be returned | all of `app/` | Warning |
| `ruff/SIM103` | R8 | An `if` returning `True`/`False` instead of the condition | all of `app/` | Warning |
| `ruff/SIM110` | R8 | A loop that reimplements `any()` or `all()` | all of `app/` | Warning |
| `ruff/SIM118` | R7 | Membership tested against `dict.keys()` instead of the dict | all of `app/` | Warning |
| `ruff/SIM208` | R8 | A double negation | all of `app/` | Warning |
| `ruff/SIM210` | R8 | `True if x else False` instead of `bool(x)` | all of `app/` | Warning |
| `ruff/SIM211` | R8 | `False if x else True` instead of `not x` | all of `app/` | Warning |
| `ruff/SIM222` | R8 | An `or` whose result is always true | all of `app/` | Warning |
| `ruff/SIM223` | R8 | An `and` whose result is always false | all of `app/` | Warning |
| `ruff/SIM401` | R8 | An `if`/`else` that reimplements `dict.get()` | all of `app/` | Warning |
| `ruff/SIM910` | R8 | `dict.get(key, None)` with a redundant default | all of `app/` | Warning |
| `ruff/SIM911` | R7 | `zip(d.keys(), d.values())` instead of `d.items()` | all of `app/` | Warning |
| `ruff/TRY203` | R8 | A `try`/`except` that only re-raises | all of `app/` | Warning |

<!-- flowcheck:providers:end -->

Provider findings are warnings: they point at suspected waste, not broken
contracts. Errors are enforced architectural rules. To consume another provider
diagnostic, add one `ALLOWLIST` entry to
[providers.py](src/flowcheck/providers.py); the provider's configuration,
parsing, suppressions and this table follow from it.

The lifecycle rules encode FlowForm's centralized construction convention:
constructing a DTO inside a service is normal, constructing `httpx.AsyncClient`
there is not. Native Litestar route-to-service delegation is normal too.

## Adapting rules to the project

CLAUDE.md allows the architecture to evolve, so the rules are constraints the
project owns, not a lock. Every escape hatch stays visible in review.

**One site.** Put a justified suppression on the reported line, or on its own
line directly above the statement:

```python
# flowcheck: ignore[FF-R3-001] this adapter is HTTP-only by design
from litestar import Request
```

Several rules can be listed (`ignore[FF-R2-001, FF-R3-004]`). A reason is
required; without one the suppression is ignored and reported as `FF-S-001`.
Suppressions that stop matching a finding are reported as `FF-S-002`, so they
cannot silently hide a later regression. Output includes a `suppressed` count.
Allowlisted provider findings can be suppressed the same way, although Ruff's
`# noqa`, Pyrefly's `# pyrefly: ignore` and Pyright's `# pyright: ignore` keep
working as usual. Naming a provider diagnostic outside the allowlist is an
unknown rule (`FF-S-001`).

**The whole project.** Add a section to the root `pyproject.toml`:

```toml
[tool.flowcheck]
warn = ["FF-R3-004"]    # report, but never block
ignore = ["FF-R9-001"]  # do not report
```

**Some folders.** Repeat a `[[tool.flowcheck.paths]]` table for each part of
the repository that needs different treatment. `match` takes
repository-relative patterns (`*` is one directory level, `**` any depth, a
leading `!` excludes); `ignore` and `warn` work as above, only for findings in
matching files:

```toml
[[tool.flowcheck.paths]]
match = ["app/integrations/**"]
ignore = ["FF-R8-001"]

[[tool.flowcheck.paths]]
match = ["app/features/**", "!app/features/surveys/**"]
warn = ["FF-R3-009"]
```

Unknown rule ids are a configuration error (exit 2) rather than a silent no-op.
Changing this configuration makes `diff` analyse the full application.

## Declared architecture

Where code lives and who may import what is declared, not programmed, in
[architecture.toml](src/flowcheck/architecture.toml). It holds the role of
every file (`app/features/*/routes.py` and `app/features/*/routes/**` are `routes`, the first matching pattern
wins) and the structural rules. Each `[[rule]]` is an ordinary rule
(suppressions, per-folder overrides, this README's table) made of constraints:

```toml
[[rule]]
id = "FF-R3-011"
severity = "error"
detection = "A feature's schemas are imported from outside that feature"
message = "A feature's schemas are its own request and response contracts."
suggestion = "Keep the schema inside its feature, or move a shared shape to app/models."

  [[rule.constraint]]
  target = ["app/features/{feature}/schemas.py", "app/features/{feature}/schemas/**"]
  allowed_consumers = ["app/features/{feature}/**"]
```

Patterns are repository-relative: `*` is one directory level, `**` any depth,
`{name}` captures one level and the same constraint can reuse it, and a leading
`!` excludes. A constraint selects files (`target`, `exclude`, `group_by` a
captured name) and restricts them with a small set of primitives:

| Primitive | Meaning |
| --- | --- |
| `allowed_consumers`, `forbidden_consumers` | who may, or may not, import the target |
| `min_consumers`, `max_consumers` | how many distinct importers each group may have |
| `allowed_dependencies`, `forbidden_dependencies` | what the target may, or may not, import (app file patterns, or package names without a `/`, such as `litestar`) |
| `transitive` | forbidden dependencies also count when reached through an import chain |
| `allowed_roles`, `require_roles` | which roles target files may have; which roles every group must contain |
| `acyclic` | no import cycles among the targets, or among groups |
| `type_checking` | count `if TYPE_CHECKING:` imports too (they never execute, so by default they don't) |

Constraints apply to files that do not exist yet: a new feature or
integration inherits them. Importers in the target's own group are not its
consumers. `just flowcheck architecture` lists each constraint with the files and
groups it currently matches, so a mistyped pattern shows up as "matches nothing
yet". An invalid declaration names the rule and constraint and stops the run.
Rules about what a file contains (FF-R3-009: a routes module holds only route
handlers) and about behaviour stay in code.

## Import locality

Locality measures how far apart, in the directory tree, code that imports each
other lives. The distance of one import is the number of directory steps from
the importing file's directory to the imported file's: up to their nearest
common directory, then down. The same directory is 0, a parent 1, a sibling
directory 2; `app/api/routers.py` importing `app/features/surveys/routes.py`
is 3. A module's composition distance is the shortest total distance of an
import chain from the app factory's module to it: `core/app.py ->
api/routers.py -> features/surveys/routes.py` is 2 + 3 = 5. Only runtime
imports count.

`check` and `diff` report `internal_imports`, `import_distance_total`,
`import_distance_max`, `cross_domain_imports` (imports between different
features or layers) and `composition_distance_max` for the files in scope, and
`diff` shows each change against the base revision. `just flowcheck locality`
breaks them down by domain, lists the furthest imports, each module's chain
from the composition root and its consumers (`--format json` for everything).

`just flowcheck files` reports the same kind of numbers for each file: syntax tokens,
functions, cognitive complexity and its most complex function; app files it
imports and that import it, external packages, and instability (imports ÷
(imports + consumers): 0 for a file only depended on, so costly to change, 1
for one that only depends on others); its furthest import, cross-domain
imports and composition distance; and its errors and warnings. Sort by any
column with `--sort`; `--format json` adds each file's role and domain.

`just flowcheck complexity` scores whole behaviours: each route (its guard and
handler), startup, each lifespan, and the handling of a raised exception (every
callback Litestar runs for it). For each it counts the app functions the
behaviour runs, their files, summed cognitive complexity, conditions, the
longest call chain, the separate entry points the framework calls, and the
FlowCheck findings inside, then combines them: `cplx + cond + 2*(fnscore-1) +
3*(files-1) + 4*(mech-1) + 2*depth + 5*find`. It scores every function the same
way, by everything calling it causes to run. The weights are a heuristic: use
the score to compare behaviours and watch a change move it, not as a
threshold.

`fns` retains the number of functions reached. `fnscore` rewards automatically
inferred boundaries: when every known path to a set of helpers passes through
one entry point, callers count that entry point once. Several callers can
share it. Another consumer calling a helper directly exposes that helper as a
separate entry point. Function references and framework callbacks also count
as consumers. Unresolved dynamic consumers remain a limitation of this
inference; it describes the known graph.
No package declarations or naming conventions are required, and methods and
free functions follow the same rules.

The function score is **entry-point count + delegation-depth penalty**. One
flat fan-out from an entry point to its helpers has no penalty. Each further
layer on the deepest internal chain adds a point, summed across boundaries;
recursive components conservatively count their members. An endpoint calling
one operation with ten leaf helpers therefore has 12 functions but a function
score of 2. Putting those ten helpers in a chain gives a score of 11. Adding
forwarding wrappers cannot earn a lower score: when a wrapper itself is
inspected, its target is expanded too. Framework entry points such as route
handlers retain their normal hand-off to the implementation.

The JSON report includes `function_score`, `boundary_count`, `nesting_penalty`
and `function_groups` with their members and depth. A function's private leaf
helpers stay in its own group; its complete implementation remains listed
when inspected in its own row. Grouping changes the function-count
term only; cognitive complexity, database effects, findings and the complete
`runs` list remain available. This is a measure of the known call graph's
encapsulation, not a proof that an abstraction has a good contract.

Endpoint hotspot limits use `function_score` (default 10), rather than placing
a limit on raw functions:

```toml
[tool.flowcheck.hotspots.behaviours]
function_score = 10
```

Individual functions' hotspot `reach` uses the same
score excluding the function itself; `raw_reach` preserves their actual
downstream function count. Hotspot `fan_out` counts distinct interfaces crossed,
so private leaf helpers add no interface count; `raw_fan_out` retains the
actual number of direct calls. The separate `delegation` measurement accounts
for their reading cost. Raw fan-out is not a reason to raise a limit.

Each function also gets a structural profile ([structure.py](src/flowcheck/structure.py)),
shown as `shape`: how many execution mechanisms it stacks. Cognitive complexity
counts decisions, so `for` -> `try` -> `with` -> `async with` around one query
scores almost nothing there, while four nested `if`s and that stack have the
same nesting depth. The profile counts depth, distinct mechanisms on one
nesting path, changes of mechanism between nesting levels, context managers
active at once, exception constructs, suspension points and the ratio of
mechanism blocks to plain operations, and the Shannon entropy of the mechanisms
on its densest path (0 bits for if/if/if/if, 2 for for/try/with/async with).
FF-C-001 warns when one path stacks four or more different mechanisms.

Concentration says where, not how much. Every statement is weighted (1 for a
plain operation, more for a mechanism block, extra for awaits, exception
translation and dynamic lookups such as `getattr`, `__mro__` or
`sys.exception()`), and nesting a different mechanism adds an edge weight. The
most concentrated region is the run of 3-20 consecutive statements, with
everything nested in them, maximising weight / statements^0.75. Its score is
the `concentration` hotspot measurement, its lines are shown by
`just flowcheck hotspots`, and hotspot findings name it when it is only part of the
function.

`just flowcheck hotspots` puts every measurement side by side, for each function
(cognitive and structural complexity, concentration, expression overhead,
conditions, reach, fan-out, fan-in, delegation cost, the independent inputs its result depends
on, syntax tokens) and each file (complexity,
summed structure, functions, imports, consumers, external packages, import
distance, cross-domain imports, syntax tokens). Each has a fixed limit: a value at or
over it is marked `!`, within 75% `~`. For every unit, `load`
sums the strongest value/limit per related signal, rather than counting
branching, structure, size or import coupling several times.

Pure rejection guards are reported as `validation`, separately from the
`cognitive`, `conditions` and workflow `paths` measurements used for warnings.
The original totals remain available as `raw_cognitive`, `raw_conditions` and
`raw_paths`. Early returns, alternative work, callable predicates and checks
of explicitly mutated local state keep their branching cost. This conservative
classification does not try to infer arbitrary side effects across calls.
File complexity and summed structural limits default to 60 each, allowing a
cohesive service to keep related workflows together. Function and workflow
limits remain separate; moving decisions into helpers does not hide them.
Code metrics are measured too ([codemetrics.py](src/flowcheck/codemetrics.py)):
each function's token-based maintainability (0-100 from Halstead volume,
cyclomatic complexity and normalized syntax tokens; lower is worse, with a
default budget of 20), and for each class its depth of inheritance, coupling
(distinct classes it refers to, builtins and typing constructs excluded),
methods and syntax tokens. Maintainability adapts the historical formula by
using `max(tokens / 6, 1)` for its size term; it is no longer Visual Studio's
line-based index. Actionable class excess is reported by FF-C-011
(in three or more categories by default) and FF-C-012 (two independent
signals or one measurement at least 1.5 times its limit).

Behaviours are graded too (each route, lifespan and the handling of a raised
exception; startup is the composition root, covered by `create_app`'s row), by
what a reader must hold to follow one rather than by how many functions it
runs: five named steps in a row read like a checklist, and inlining them would
lower a function count while making the code worse. The measures are its
decisions throughout its implementation (cognitive complexity), its `paths` (one
plus each extra way through its functions, from the control-flow graph,
counting branches and explicit raises but not every exception a call may
raise), its `indirection` (the longest working chain across inferred boundaries;
an operation is working when its implementation decides or performs an
effect, and one-line hand-offs and pure vocabulary are not working hops),
the tables it `writes`, the architectural
`domains` it reaches (a feature laid out as routes, service and repository is
one; the layers designed for sharing, repositories, capabilities, models,
integrations and database, are listed but not counted, so reusing a shared
query is free while reaching into another feature is not) and its framework `mechanisms` (the handler and its own guards). Failure
handling adds the failure model's `decisions` (most times one exception's class
is decided on) and `setup` (registering and building functions, class-keyed
tables). The effective function score is graded; raw functions run and
conditions are shown without count limits. A route is
measured by what is its own: middleware and guards that two or more routes run
are measured once, in a `shared: ... (N routes)` row.

Private helper decisions remain in the behaviour's graded cognitive workload
and paths, so distributing checks across small functions cannot erase them.
`visible_cognitive` and `visible_paths` retain the interface-only view;
`raw_cognitive`, `raw_paths`, `raw_indirection` and their detail fields remain
available. Working indirection still uses interfaces, and the function score
still detects deep forwarding chains. Effects retain their full scope.

Functions and behaviours also measure `delegation`: the reading cost of
following same-module helpers. Each helper contributes
`1 / (max(1, steps, body_tokens / 20) * max(1, uses))`. Body tokens exclude
signatures, layout, comments and docstrings. Names and literals each count as
one token, regardless of character length, so descriptive names incur no
penalty. Steps count operations and decisions; an if/raise pair is one check,
and returning a value
unchanged adds no step. Known value references (such as callbacks) contribute
no implementation-hop cost. Costs are a heuristic, not a judgment that a
function is permitted or forbidden. A reused existence check, a substantial
conversion, or a complete validator can justify extraction even with one
caller; an isolated one-off check saves less reading. More helpers still add
cost, including a flat fan-out. The default delegation limit is 4.

Each function's JSON row includes `contribution`: its classification, returned
expression `return_tokens`, executable `body_tokens`, meaningful `steps`, call sites,
references and `delegation_cost`. Character counts remain informational only. `just flowcheck query metrics` exposes the same
assessment. Besides the aggregate delegation budget, FF-R1-002 reviews an
isolated same-module helper when its own reading cost is at least 0.75. Thus a
one-off tiny check can warn even when its caller's total delegation is low;
substantial or reused helpers cost less. Cross-module work interfaces,
framework callbacks and forwarding layers retain their separate treatment.
This is a review warning, not a ban on single-caller functions. Cohesion and
the meaning of a public service operation still require review; neither a
descriptive name nor a private prefix proves them.

The app factory (`app.core.app.create_app`) assembles the application and grows
with its configuration. Its function token count is measured but ungraded
(`ungraded: ["tokens"]` in JSON). Its other function measurements still apply,
and other functions in the same file retain their token limit.

FF-R2-008 checks the writes themselves: FlowForm commits nothing per request
(no SQLAlchemy autocommit handler; services open `session.begin()`), so a
database write that no transaction covers on its path from an endpoint, in its
own function or around any call leading to it, is discarded.

Functions, behaviours, files and classes treat a modest limit crossing as advisory. Warnings
need two independent over-limit signals, or one measurement at least 1.5 times
its limit (inverted for maintainability). Cognitive complexity and conditions
share one decision signal; shape and concentration share structure; tokens and
maintainability share size; reach and fan-out share coupling. For behaviours,
cognitive complexity and paths share control flow, and function score and
indirection share navigation. File imports, external packages, import distance
and cross-domain imports share one coupling signal. Three independent signals (configurable through
`categories`) make a hotspot. Setting `categories = 1` makes one signal a
hotspot and therefore actionable. JSON rows retain all raw `over` and `near`
measurements and add `signals`, `severe`, `actionable` and `hotspot`.

FF-C-002 and FF-C-006 report function and behaviour hotspots; FF-C-004 and
FF-C-007 report other actionable excess. Files and classes use the same warning
threshold through FF-C-003/005 and FF-C-011/012. Each actionable spot is reported
once. Advice favours simplifying work and extracting cohesive operations whose
substance or reuse justifies a call, rather than splitting to satisfy a limit.
Findings and recent changes are shown but never count, so a hotspot depends
only on the code.
Structural shape excludes simple exit guards: an `if` without an `else` whose
only statement is `raise`, `return`, `break` or `continue`. These guards still
count towards decisions and possible paths; their awaits and exception
translations are still measured. Putting a guard inside a transaction therefore
does not add a structural layer that can be hidden by extracting a tiny helper.
Every finding says what its measurements are made of and what to do about
each ([explain.py](src/flowcheck/explain.py)): which parameters, model columns,
constants and callee results make up `inputs`, which lines carry the cognitive
complexity, which path stacks mechanisms, which statement makes a function
long, which files a file imports or is imported by. `inputs` stops at the
function's boundary (`Flows.inputs`): where callers got their arguments, or how
a model declares its columns, is not the function's input.
A file measurement can be left ungraded for files whose role makes it
meaningless, such as a shared vocabulary every layer imports: list it under
`[tool.flowcheck.hotspots.unlimited]` (`"app/models/schema/enums.py" =
["consumers"]`). It is still measured and shown, but never over or near a limit.
Limits and the number of categories are set in `[tool.flowcheck.hotspots]`:

```toml
[tool.flowcheck.hotspots]
categories = 3
functions = { cognitive = 12, tokens = 360 }
files = { tokens = 2400 }
```

Size judgments use normalized Python syntax tokens, not source lines or raw
character length ([size.py](src/flowcheck/size.py)). AST normalization removes
optional parentheses and wrapping differences before counting meaningful
lexer tokens. Comments, blank lines, indentation and module/class/function
docstrings contribute nothing. Identifiers, keywords, operators, punctuation
and literals count as syntax units; `survey_version` costs the same as `x`.
Runtime string literals still count as one literal, including strings that
contain `#` or blank lines. Structural measurements count actual operations,
branches and dependencies, rather than physical lines.

The default size budgets are 300 tokens per function and 1,800 per file or
class. Configuration keys previously named `lines` must be changed to `tokens`,
including entries under `unlimited`; numeric line budgets are not token
budgets. Line numbers remain in locations and source excerpts only.

### Call contracts and conventions

Equivalent components should follow equivalent contracts. Import constraints
say what a role may import; call contracts in `architecture.toml` say what its
code may call: `allowed_calls` (app functions, or methods on an injected app
class, in these files), `allowed_constructions` (app classes it may build) and
`forbidden_operations` (operation kinds it may not perform itself). FF-R3-017
holds route handlers to one: their own feature's service (module functions, or
an injected service instance, so a service that needs instantiating fits too),
capabilities, and schemas and errors; never a repository, a session operation,
a transaction, or another feature's or a guard's internals.

FF-N-001 holds service and repository signatures to one order: the session,
the acting user (an identity whose entity is `user`), resource ids (the other
declared identities), then data. Parameters are classified by annotation and
`system.toml`, so the rule follows the identities as they grow.

FF-N-002 holds repositories to explicit statement preconstruction: the code
that runs per call (each coroutine, and the module functions it reaches) only
executes statements built at import, passing values as execution parameters. It
reports a SQLAlchemy constructor (`select`, `insert`, `bindparam`, `func.*`, a
loader option, ...) called there, a generative method (`.where`, `.values`,
`.options`, `.params`, ...) applied to a module-level statement, and a call to
a statement-building function in another app module. A function only
module-level code calls is a builder and runs once. A genuinely dynamic
statement, such as a partial update's SET clause, is suppressed with its reason.

### The system model: endpoints, data, stores and contracts

[system.py](src/flowcheck/system.py) sees the application as data moving
between components. From the code it extracts every mounted endpoint (handler,
the middleware and guards that run first, parameters, response schema), every
ORM table and the store it belongs to (by declarative base), each endpoint's
database reads and writes (through the operation model, attributed to the
tables each statement names, including those behind a relationship it
navigates, such as `selectinload(Role.permissions)` and its secondary table) and the fields each response
sends, nested schemas included. Identities are resolved through annotations and
aliases: `PathSurveyId` and `Mapped[SurveyId | None]` are both the survey
identity.

SQL effects follow local and module-level statement parts, including typed
assignments, imported column lists and qualified builder calls. Builders are
followed through their return expressions, up to two calls deep. Constructing
an unrelated SQL expression or defining a nested builder does not make it
part of the executed statement; data-modifying CTEs remain writes.

[system.toml](src/flowcheck/system.toml) declares what code cannot say: which
base is which store; what each id type identifies, which stores may hold it,
and whether it is personal or secret; sensitive field names; named guarantees
(authenticated, authorized, ...) with the functions that establish them and
their lifetime; and one operation contract per endpoint (`requires`,
`establishes`, `effects`, `produces`). Unknown guarantees, identities or
lifetimes are configuration errors.

Rules hold the code to it: an endpoint without a contract, or a contract
without an endpoint (FF-R3-013); effects differing from the contract
(FF-R3-014); one identity passed where another is expected, including str
identities type checkers cannot tell apart (FF-R3-015); an identity stored
where it may not be, such as a person's id in the response database
(FF-R3-016); a required guarantee not established before the work, with the
causal path endpoint -> handler -> effects (FF-R5-009); a secret or sensitive
field in a response (FF-R5-010); and a requirement nothing in the system can
establish (FF-R5-011). `just flowcheck query system` shows the model;
`just flowcheck query system SurveyId`, a table or an endpoint shows one item's
lifecycle: who consumes, produces, stores and exposes it.

### Modernisation and suggestions

Mandatory modernisation for Python 3.14 is Ruff's: `pyproject.toml` selects
every pyupgrade rule (builtin generics, `X | None`, PEP 695 type parameters,
`super()`, `datetime.UTC`, `StrEnum`, f-strings, ...), naive-UTC datetime calls,
explicit `strict=` on `zip`/`batched`/`map`, exception chaining, and the
simplifications with one established form (`enumerate`, `pairwise`,
`removeprefix`, literals, no `else` after `return`, ...). FlowCheck does not
duplicate them.

FlowCheck's modernisation rules (`FF-M`) cover what Ruff's catalogue does not,
checked against Ruff 0.17 with every rule and preview enabled. One is a
warning: an obsolete `from __future__ import annotations` (FF-M-001; Python
3.14 defers annotations itself, and the ORM models were verified to map without
it). The others are *suggestions*: alternatives worth considering, whose fit
depends on intent: an if/elif chain on one subject as `match` (FF-M-101),
dataclass `slots`/`frozen`/`kw_only` (FF-M-102; frozen only when no code assigns
the fields after construction), `TaskGroup` and `asyncio.timeout` (FF-M-103),
`itertools.batched` (FF-M-104) and `Self` (FF-M-105).

A rule with severity `suggestion` is never a finding: `check` and `diff` leave
it out and it never fails a run. `just flowcheck suggest` lists suggestions,
filtered by `--category` (modernisation, complexity, ...) and `--confidence`
(high, medium, low: how sure FlowCheck is that the alternative fits, separate
from how sure it is of the pattern). `just flowcheck diff --suggestions` lists the
suggestions a change introduces.

### Operations and control flow

Two shared facts let rules ask what code *does* and in what order, instead of
matching syntax (`ctx.operations`, `ctx.cfg(function)`).

**The operation model** ([operations.py](src/flowcheck/operations.py)), like
Roslyn's `IOperation`, classifies every call site, and the statements that mean
something on their own, once: `read` and `write` (of the database or an
external service), `validation` (`model_validate`, `if ...: raise`, `assert`),
`delegation` (a call that is all its function does), `acquire` and `release`
(HTTP clients, sessions, connections, files; every `with` item), `global_state`,
`dispatch` (`isinstance`, `type(x)` used to choose), `hidden_input`
(`sys.exception()` and other interpreter state), `conversion`, `compute` (a pure
app function) and `call`. R4-002 and the R6/R9 read rules use it instead of
their own lists. `just flowcheck query operations TARGET` lists it.

**Control-flow graphs** ([cfg.py](src/flowcheck/cfg.py)) have one node per
statement plus `ENTRY`, `EXIT` and `RAISE`. Edges carry every way control passes
along them (`next`, `true`/`false`, `loop`/`back`/`done`, `break`, `continue`,
`return`, `case`, `enter`, `exception`, `raise`, `reraise`). Statements that
call, await or subscript may raise to the innermost handler, through `finally`
or out of the function; returns pass through `finally`. Rules ask for a path
that escapes some statements, whether one statement dominates another, and what
lies between two statements. FF-R2-007 uses them to find a resource that some
path (an exception or an early return) leaves without releasing; FF-R6-005 to
find a condition tested again where every path has already decided it.
`just flowcheck query cfg FUNCTION` prints the graph (`--mermaid` for a diagram).

### Asking about the code: `just flowcheck query`

[query.py](src/flowcheck/query.py) answers precise questions for people and
agents. Every answer names things the same way: an entity (module, class,
function, method) by its qualified name and `file:line-end`, and a relation
(`calls`, `references`, `imports`, `inherits`, `framework`) where it happens:
the call site, the import line, the base class. Text is the default; `--json`
gives the same answer as data.

| Question | Answers |
| --- | --- |
| `locate TARGET` | file, lines, signature, docstring, parent |
| `outline FILE` | classes and functions with lines; the file's role and domain |
| `callers` / `callees TARGET` | who calls it or what it calls, with call-site lines (`--depth`, `--relations`) |
| `imports` / `consumers FILE` | app imports with line, distance and cross-domain flag; third-party and standard-library packages; who imports it |
| `path SOURCE TARGET` | the shortest chain between two entities, each step with its line |
| `graph TARGET` | entities and relations around a target (`--depth`, `--direction`, `--relations`, `--mermaid`) |
| `flow FILE:LINE` | value provenance at a line |
| `inputs FUNCTION` | the values from outside a function its result depends on |
| `behaviour [NAME]` | routes, lifespans and failure handling, or everything one runs (with the failure model's decisions and wiring) |
| `source SYMBOL` | the exact source of one function, class or method, decorators included, with line numbers |
| `tests TARGET` | test files that import or name the symbol's module and mention it, with the lines |
| `effects TARGET` | `operations` narrowed to reads, writes, resources, global and hidden state |
| `schema TABLE` | a table's store, columns and identities, and the endpoints that read or write it |
| `operations TARGET` | what each call and meaningful statement does, with lines (`--kind`) |
| `cfg FUNCTION` | the control-flow graph, exceptional paths included (`--mermaid`) |
| `system [NAME]` | the system model, or one identity's, table's or endpoint's lifecycle |
| `metrics TARGET` | hotspot measurements against limits with explanations, complexity dimensions, the most concentrated region |
| `findings TARGET` | findings inside a function, class or file (`--rule` prefix) |
| `constraints FILE` | the declared architecture rules that apply to a file |

`TARGET` is a qualified name, a short name or `Class.method`, a file, or
`FILE:LINE` (the innermost function there). A short name matching several
entities is an error listing them, never a guess. Lists stop at `--limit`
(default 40) and say so. Most questions take one to two seconds.

### External-operation path queries

`just flowcheck query io-paths app.features.surveys.routes.get_survey` (or a
function's `FILE:LINE`, with `--json` for structured results) projects the
existing control-flow graphs and operation classification into ordered I/O
sequences. Application helper calls are followed; recognized repository,
integration and typed client boundaries are leaves. Library implementations
are never traversed. Proven pure helpers need no expansion.

`check` JSON includes `route_paths` for mounted handlers, with source ranges,
conditions, steps, normal/raised/bounded exits, DB/external counts and ASCII
text. The VS Code extension caches these beside diagnostics for route hovers.
The scope is handler code, excluding middleware, guards and dependency phases.

Counts describe recognized boundary invocations, not network round trips or
individual SQL statements. Unknown calls, effectful conditional/deferred
expressions, recursion and traversal limits are marked partial. Loops show
zero or one iteration; exception handler alternatives are conservative.
Implicit library exceptions are not enumerated and path feasibility is not
proven. The defaults are 24 path alternatives, 64 operations, 12 application
call levels and 4,000 CFG visits per queried root. No declaration of paths in
`system.toml` is necessary.

### Complexity dimensions: what the code does versus how it is written

Configuring a telemetry SDK is inherently involved; that does not oblige the
code to be visually or structurally involved too. `flowcheck dimensions`
([dimensions.py](src/flowcheck/dimensions.py)) measures each function along
separate dimensions, each at the scope where it exists and each pointing at
the line responsible, and never sums them:

| Dimension | Scope | Measurements |
| --- | --- | --- |
| Visual | expressions, annotations | composite expression depth, call width, behaviour inlined into arguments (lambdas, conditionals, comprehensions), annotation depth |
| Structural | statements | structural execution complexity (shape) |
| Configurational | construction graph | constructions, construction nesting, locals shared between calls, process-wide state installed (`set_*`) |
| Contextual | lexical scope | enclosing locals a nested function captures, nested functions that escape, the frontier (most live values plus open blocks at one statement) |
| Lifecycle | resource states | releases, and releases exposed in one `finally` (skipped if an earlier one raises) |
| Behavioural | execution boundaries | code defined here that runs later, distinct roles |

No dimension counts functions or statements, so extracting a nested function
into a top-level one bound with `functools.partial` is not penalised. The
configurational measurements describe what the code has to do and stay put
under such a refactor; the others describe how it is written and fall.
`tests/fixtures/observability/` holds such a pair (the current
`app/integrations/observability.py` and a refactor keeping every provider and
instrumentor), and `test_dimensions.py` checks exactly that.

Four rules report the patterns by cause: an escaping closure that captures
three or more of its definer's locals (FF-C-008), a lambda carrying a decision
passed into an object being constructed (FF-C-009), a function with three or
more roles that run at different times (FF-C-010), and a `finally` block
releasing several resources in sequence, where one failing release skips the
rest (FF-R2-006; `ExitStack` runs them all).

### Solvers: the failure model, equality saturation and graph similarity

Three analyses go beyond pattern matching, each scoped to this codebase and
the framework it uses rather than to Python in general.

**The Litestar failure model** ([failure_model.py](src/flowcheck/failure_model.py),
[symbolic.py](src/flowcheck/symbolic.py)) describes, in code, how the installed
Litestar turns a raised exception into a response: status-code entries first,
then the nearest class in the exception's MRO among `exception_handlers`, with
the problem-details plugin's entries (`HTTPException` when
`enable_for_all_http_exceptions` is set, every key of
`exception_to_problem_detail_map`) replacing the app's; with no handler, an
HTTP exception keeps its status and anything else is a 500. The exceptions are
finite: the app's, Litestar's HTTP exceptions (client exceptions carry 4xx,
server exceptions 5xx) and `Other`. Every failure callback is executed
symbolically once per exception class that reaches it, with `isinstance`, MRO
walks and class-keyed tables decided concretely and an HTTP exception's
`status_code` kept as a Z3 integer. Z3 then proves, or finds a counterexample
for: a callback deciding on a status other than the response's (FF-R5-007), a
server error the logging hook leaves unlogged or a client error it logs as a
failure (FF-R5-008), a branch no exception reaching the callback can take
(FF-R8-006), and a callback Litestar selected by class that dispatches on the
class again to return different responses (FF-R8-007): registering each class
as its own key would let Litestar do it. A callback using anything the evaluator does not model is skipped,
never guessed about.

**Equality saturation** ([egraph.py](src/flowcheck/egraph.py)) puts a function's
side-effect-free expressions in an e-graph (parameters, single-assignment
locals replaced by their value, attribute reads, subscripts, tuples,
comparisons, boolean operators, conditionals, pure builtins and app functions
the effect analysis proves pure) and applies rewrites that are safe for those:
indexing a literal tuple, double negation, negated comparisons, identical
branches, `True if c else False`, literal folding, and inlining a pure
one-line helper. Extraction picks the cheapest form of each class (1 per
operation, names and constants free). FF-R7-002 reports a written expression
with an equivalent form at least two operations cheaper. The function's
`overhead` (written cost minus the cheapest DAG, where an equivalence class
computed twice is paid once) is a minimum-description-length view of repeated
and reducible computation, and a hotspot measurement.

**Graph similarity** ([similarity.py](src/flowcheck/similarity.py)) fingerprints
each function's provenance graph, and the backward slice of each return or
raise in it, with Weisfeiler-Lehman hashing over labels that leave local names
out (parameters by position, calls by callee, fields, globals and conditions).
Equal fingerprints in different functions are duplicated logic that renaming
and reordering cannot hide (FF-R6-004).

Locality is a measurement of structural complexity, never a finding: moving a
module closer to one consumer can move it away from others, and flattening
directories to improve the numbers would destroy meaningful separation.

**Security models.** Authentication and guard guarantees come from reviewed
models pinned by source hash (see [Guarantees and limits](#guarantees-and-limits)).
Changing that code never blocks: the guarantees are withheld and a coverage note
appears. `just flowcheck contracts` shows which models changed and prints each new
hash; after reviewing the implementation, record it in `SECURITY_CONTRACTS` in
[semantic/contracts.py](src/flowcheck/semantic/contracts.py). The command exits
1 until every model is reviewed, so CI can surface it.

## Diagnostics and exit codes

`FF-R3-005` flags manual request-validation guards such as
`if not project_id: raise ValueError(...)` in mounted route bodies. It uses the
mounted path (including router prefixes), explicitly marked query/header/cookie
inputs, request-body data and known request parameter dictionaries. Local input
aliases and built-in exception aliases are followed. The error points at the
`raise` statement and includes the guard and input origins as evidence.
Use framework parameter/schema constraints for input validation; business checks
belong in services with centrally mapped application errors. Generic exceptions
do not carry a client-error status and can become HTTP 500 responses.

This rule does not ban deliberate Litestar HTTP exceptions or application error
types, and it does not classify every unexpected failure as invalid input. It
checks direct raises under input-dependent guards, without proving a branch is
unreachable or inferring arbitrary validators hidden in helpers.

VS Code/Cursor can show findings directly in the editor. Use the repository's
**Flowcheck: Check Workspace** task, or install the manual-command extension
described in the [editor extension guide](../flowcheck-vscode/README.md).

`FF-R5-005` uses the semantic graph's mounted handler paths, including router
prefixes. Each consumed URL parameter must use `FromPath[T]`,
`Annotated[T, PathParameter(...)]`, or a resolvable assignment alias such as
`PathDatabaseId = Annotated[DatabaseId, PathParameter(gt=0)]`. Import aliases,
reexports and quoted annotations are supported. A matching name alone is
insufficient; a named `type PathId = Annotated[...]` hides the native metadata in
the supported Litestar 2.25 signature parser and is rejected when no effective
outer path marker exists. `SkipValidation` on a path argument is also rejected.
Unused URL slots, unmounted functions, query arguments and service arguments are
outside this rule. Dynamic annotation factories are not evaluated; use an
explicit native declaration or a justified suppression.

This enforces the path annotation, not every possible value constraint.
`FromPath[int]` declares an integer path parameter but does not imply `gt=0`.
Pydantic constraints hidden in a shared alias are not promoted into Litestar
validation guarantees, and the rule does not claim that a defensive branch is
unreachable. Existing architecture checks still apply to where API aliases live.

Every finding includes rule, root cause, provider, relative path, one-based line
and column, enclosing symbol, message, evidence, severity, confidence,
corrective action and a fingerprint.

`--format json` emits one document with `schema_version: 1`. `check` has a
`diagnostics` array; `diff` has `diagnostics.introduced`, `.existing` and
`.resolved`. An analysis failure emits an `error` field. Missing providers,
provider failures, invalid Python, invalid configuration, invalid baselines and
empty Pyright runs never become clean results.

| Exit code | Meaning |
| --- | --- |
| 0 | No blocking errors (`diff`: no *introduced* blocking errors) |
| 1 | Blocking errors (`contracts`: a security model needs review) |
| 2 | Analysis, configuration, or command usage failure |

`semantic_analysis` reports execution coverage separately from findings; `diff`
includes baseline and current coverage. Unsupported execution has
`complete: false` with source-located reasons. `just flowcheck graph --format json`
exposes contexts, call/binding/injection edges, parameter and result facts,
symbolic identities, lifecycle owners, database identity, operations and
unresolved sites. Identities contain no runtime user data. An incomplete graph
is not a proof of clean code.

Complexipy supplies cognitive complexity. Supplementary counts report redundant
operations, architectural violations and potentially unnecessary abstractions.
No combined quality score is calculated.

## How it works

flowcheck has three parts. The **declared architecture**
([architecture.toml](src/flowcheck/architecture.toml), evaluated by
[constraints.py](src/flowcheck/constraints.py)) decides where code lives and
who may import what. The **semantic engine** decides what code does and which
guarantees it establishes. **Measurements** (cognitive complexity, import
locality, root-cause counts) report structural complexity without blocking.

Astroid supplies syntax trees, scope lookup, import alias resolution and local
value inference. Grimp supplies the module dependency graph; flowcheck adds the
nested namespace modules Grimp skips (such as `app/integrations/auth0/`) using the
same Astroid trees. Local calls are followed through resolved imports and
aliases, including across modules; unresolved dynamic calls remain unknown.

A shared semantic execution layer follows the actual application factory,
router composition, provider declarations and overrides, startup-owned instances,
registered lifespans and explicit worker `__main__` runners. Bound arguments,
return identities, object/container aliases, closures, awaited calls, branches
and exception paths share one state model. The interpreter records neutral
facts (constructions, reads, validations, retentions, route security) with their
execution lifetime and phase; checks decide which facts are violations.
Structural checks use the AST and import graph. The
[semantic analysis guide](../../docs/AI%20code%20quality%20tooling/Semantic-analysis.md)
describes the supported patterns and framework contracts.

Checks can also draw on shared facts, each built only when a check asks:
inferred types from a private Pyrefly type server (`ctx.types`), NetworkX call
and import graphs and value provenance (`ctx.graph`), side-effect analysis
(`ctx.effects`) and what each function contributes (`ctx.contributions`). See
[Adding or changing a rule](#adding-or-changing-a-rule).

### Layout

| Layer | Modules | Owns |
| --- | --- | --- |
| Rules | [registry.py](src/flowcheck/registry.py), [checks/](src/flowcheck/checks/) | Rule metadata and checks, one module per root cause; [checks/declared.py](src/flowcheck/checks/declared.py) registers the declared rules |
| Declared architecture | [architecture.toml](src/flowcheck/architecture.toml), [constraints.py](src/flowcheck/constraints.py) | File roles and structural rules as data; the constraint primitives that evaluate them |
| Engine | [engine.py](src/flowcheck/engine.py), [sites.py](src/flowcheck/sites.py) | Visiting subjects, path scoping, building diagnostics, rule interactions |
| Vocabulary | [architecture.py](src/flowcheck/architecture.py), [vocabulary.py](src/flowcheck/vocabulary.py) | FlowForm layers, conventions and symbols, and the path pattern language; library symbol catalogs |
| Facts | [project.py](src/flowcheck/project.py), [parameters.py](src/flowcheck/parameters.py), [syntax.py](src/flowcheck/syntax.py), [typeserver.py](src/flowcheck/typeserver.py), [graphs.py](src/flowcheck/graphs.py), [flows.py](src/flowcheck/flows.py), [operations.py](src/flowcheck/operations.py), [cfg.py](src/flowcheck/cfg.py), [system.py](src/flowcheck/system.py), [system.toml](src/flowcheck/system.toml), [failures.py](src/flowcheck/failures.py), [failure_model.py](src/flowcheck/failure_model.py), [symbolic.py](src/flowcheck/symbolic.py), [effects.py](src/flowcheck/effects.py), [contribution.py](src/flowcheck/contribution.py) | Astroid/Grimp project model, shared syntax helpers, inferred types from a private Pyrefly type server, NetworkX call and import graphs, value provenance, the request-failure pipeline, side-effect analysis and abstraction contribution |
| Semantic model | [semantic/](src/flowcheck/semantic/) | Interpreter, call models, FlowForm composition, security contracts |
| Policy and output | [policy.py](src/flowcheck/policy.py), [providers.py](src/flowcheck/providers.py), [settings.py](src/flowcheck/settings.py), [cli.py](src/flowcheck/cli.py), [git.py](src/flowcheck/git.py) | Suppressions and per-folder configuration, provider allowlist and runners, metrics, diff |
| Measurement and views | [locality.py](src/flowcheck/locality.py), [files.py](src/flowcheck/files.py), [behaviour.py](src/flowcheck/behaviour.py), [structure.py](src/flowcheck/structure.py), [hotspots.py](src/flowcheck/hotspots.py), [dimensions.py](src/flowcheck/dimensions.py), [egraph.py](src/flowcheck/egraph.py), [similarity.py](src/flowcheck/similarity.py), [visual.py](src/flowcheck/visual.py), [visual.html](src/flowcheck/visual.html) | Import locality, per-file metrics, behaviour and structural complexity, hotspots; the interactive diagram |

The engine visits the project, its files, imports, functions, their calls,
mounted handlers and semantic event groups once each, and hands every subject
to the checks that subscribed to it, skipping subjects outside a rule's
`paths`. It turns each hit into a diagnostic from the rule's declared
metadata, then applies declared interactions: a rule that `supersedes` another
removes that rule's finding at the same line, and a primary check replaces a
`fallback` check's identical finding (for example, semantic FF-R6-001 over the
straight-line scan).

## Adding or changing a rule

1. **Is it structural?** A rule about where code lives or who may import what
   needs no code: declare it in
   [architecture.toml](src/flowcheck/architecture.toml) (see
   [Declared architecture](#declared-architecture)) and add a case.
   Otherwise, if the rule needs a new symbol, layer or convention, add it to
   [vocabulary.py](src/flowcheck/vocabulary.py) (third-party symbols) or
   [architecture.py](src/flowcheck/architecture.py) (FlowForm layers and owned
   symbols).
2. **Declare and check.** In the `checks/` module for the root cause, declare
   the rule once and attach one or more checks:

   ```python
   HTTP_ERROR_IN_BUSINESS = rule(
       "FF-R3-004",
       root_cause="R3",
       severity="error",
       detection="Feature business logic constructs a recognized Litestar HTTP exception",
       message="Feature business logic constructs an HTTP error.",
       suggestion="Raise an application error and map it centrally in api/errors.py.",
   )


   @HTTP_ERROR_IN_BUSINESS.check(CallSite)
   def http_error_in_business(call, ctx):
       if a.is_feature_business(call.module) and call.target in v.HTTP_EXCEPTIONS:
           yield hit(call.node, f"Resolved exception: {call.target}")
   ```

   | Subject | Receives | Use for |
   | --- | --- | --- |
   | `ModuleSite` | each source file, with its repository path | file roles and repository shape |
   | `ImportSite` | one resolved import statement | dependency boundaries |
   | `FunctionSite` | each function | shape of a function body |
   | `CallSite` | each direct call with its resolved target | forbidden calls or constructions |
   | `Handler` | each actually mounted route with its full path and parameters | request-boundary rules |
   | `EventKind.X` | the semantic events of kind X at one line and target, one per modeled invocation | cross-call data flow and lifetimes |

   **Where it applies.** By default a rule sees all of `app/`. Pass
   `paths=` to `rule(...)` to restrict it, and its checks are never called for
   subjects in other files: route-level rules use
   `paths=a.patterns("routes")`, feature business rules
   `paths=a.feature_business_paths()`. Patterns are repository-relative, with
   `!` to exclude. The rules table shows each rule's paths, and projects can
   still ignore or downgrade a rule per folder in `[tool.flowcheck]`. Inside a
   check, `a.role(path)`, `a.matches(path, patterns)` and
   `a.feature_package(path)` answer location questions directly.

   `hit(node, *evidence, message=..., suggestion=..., severity=...)` overrides
   the declared defaults for one finding; a lower severity also lowers the
   confidence. `ctx.project`, `ctx.arch`, `ctx.execution` and `ctx.memo(...)`
   share facts between checks. Use `fallback=True` for a structural check that
   only covers code the semantic model cannot reach, and `supersedes=(...)` when
   one rule's proof makes another rule's report redundant.

   **Need a type?** Astroid only knows types that are annotated or constructed
   nearby. For an alias, loop variable, call result or attribute, ask the type
   server, which answers with Pyrefly's inferred type as qualified names that
   match the vocabulary:

   ```python
   if ctx.types.symbols(receiver) & v.ASYNC_SESSIONS:
       ...
   inferred = ctx.types.of(node)  # InferredType: kind, name, args, literal
   ```

   An empty answer means unknown: the check must stay correct, only less
   precise. Each project starts its own private server on the first query and
   stops it after the rules run, so `diff` asks each revision about its own
   code. A server that cannot start is an analysis error, never a clean result.
   Pyrefly does not infer unannotated parameters, so annotations remain the
   source of truth for them.

   **Does a function have effects?** `ctx.effects.is_pure(symbol)` is true
   only when calling it provably does nothing but compute its result: it binds
   local names, branches, loops and returns, and calls only other pure
   functions or builtins in `vocabulary.PURE_FUNCTIONS`. A raise, assert,
   await, try/with, import, attribute or item write, global state, nested
   definition, decorator or any unresolved call counts as an effect, so the
   answer errs towards "has effects". `effects.result_discarded(call)` tells
   whether a call's result is thrown away (FF-R8-002 combines the two).

   **What does a function contribute?** `ctx.contributions[name]` classifies
   each function's body as `forwards` (passes its parameters on to one call),
   `constant`, `constructor` (builds one object from parameters and
   constants), `repackage` (regroups its parameters) or `work`, with its call
   sites (`callers`) and whether it is also used as a value (`referenced`,
   e.g. a callback), and `size`, the length of the returned expression on one
   expression (`size`, informational only). Executable `body_tokens`,
   `return_tokens`, meaningful `steps` and `delegation_cost` quantify substance
   and reuse. FF-R1-002 reports small one-off value wrappers unless the returned
   configuration exceeds 20 syntax tokens. For
   same-module work helpers it uses the adjusted reading cost (at least 0.75),
   so adding one small decision no longer automatically justifies extraction.
   Substantial validators and reused checks remain lower-cost abstractions.

   **Need a graph?** `ctx.graph` holds NetworkX graphs of the project, built
   once per analysis: `calls` (what can make what run: interpreted calls,
   static references such as a handler listed in a router, imports and
   framework hooks, each edge labelled `via`) and `imports` (runtime imports;
   `TYPE_CHECKING` imports never execute and are left out). Nodes are
   qualified names, matching `project.functions` and execution symbols.

   ```python
   if site.name not in ctx.graph.reachable:  # no entry point runs it
       ...
   chain = ctx.graph.path(handler, target)  # shortest call chain
   cycle = ctx.graph.cycle(ctx.graph.imports, a, b)  # a cycle through a -> b
   networkx.immediate_dominators(ctx.graph.calls, root)  # any NetworkX algorithm
   ```

   Entry points are the execution model's entries, the app factory and
   `architecture.ENTRY_MODULES` (modules a tool runs directly, such as
   Alembic's `env.py`). A function the framework calls without a visible
   reference (a dunder, an override of a third-party hook, or anything with a
   registering decorator) counts as reachable from its class or module, and a
   method counts as used when its name is accessed anywhere, because dynamic
   dispatch is not followed.

   **Where does a value come from?** `ctx.graph.flows` is a dependence graph
   over every function, module and class body (including code no entry point
   reaches). `flows.point(node)` gives the point for an Astroid call, assigned
   name, `return`, `raise` or condition. Queries follow calls in their calling
   context, so a value traced into a shared helper comes back out to the
   caller it came from:

   ```python
   flows = ctx.graph.flows
   status = flows.point(call)
   flows.origins(status)  # backward slice: values and conditions it depends on
   flows.sources(status)  # the leaves: parameters, constants, external calls
   flows.guards(flows.point(write))  # conditions deciding it runs, innermost first
   flows.affects(flows.parameter(function, "x"))  # forward slice
   flows.chain(source, target)  # one dependence path, for evidence
   ```

   A guard clause (`if not ok: return`) guards the rest of its block, and the
   conditions choosing between `return 404` and `return 500` are origins of
   the return. The graph over-approximates (unknown calls depend on all their
   arguments; containers and object fields are not tracked per key or per
   instance), so "does not depend on" is the reliable answer. `flowcheck flow
   FILE:LINE` prints the same answers for a line while writing a rule.

   **Rules about failure handling** use the request-failure pipeline
   ([failures.py](src/flowcheck/failures.py)): every callback Litestar runs for
   one raised exception (exception handlers, the problem-details map, the
   exception logging hook), found through their registrations, with the points
   in each that hold the exception and the types Litestar already dispatches on.
   `pipeline(ctx)` in [checks/r6_derivations.py](src/flowcheck/checks/r6_derivations.py)
   shares one per analysis; FF-R6-002 and FF-R8-003 are built on it.
3. **Need a new semantic fact?** Add an `EventKind`, and record it from a call
   model (`@CALLS.symbol(...)`, `@CALLS.method(...)` in
   [semantic/libraries.py](src/flowcheck/semantic/libraries.py)) or from
   [semantic/flowform.py](src/flowcheck/semantic/flowform.py). Record what
   happened and in which context, never whether it is allowed.
4. **Add a case** to [tests/rule_cases.py](tests/rule_cases.py): an incorrect
   variant plus corrected and justified variants. Then regenerate the table
   above with `just flowcheck rules` and paste it between the markers.

`tests/test_registry.py` fails when a rule lacks a check or a case, or when the
table is out of date. Configuration, suppressions, metrics, JSON output and the
editor integration pick up a declared rule automatically.

`diff` reads immutable temporary snapshots without changing the index, branch
or checkout, and analyses both revisions in full before selecting scope. Scope
includes transitive imports and consumers in either revision, so a change can
introduce a finding in an unchanged caller. A root provider configuration or
`CLAUDE.md` change selects the whole application. Findings are matched as a
multiset by rule, severity, symbol, source expression and path, so moving lines
does not introduce findings; Git-detected renames are matched across paths.
Metrics use the same scope on both sides.

## Guarantees and limits

- A `Grant` annotation alone establishes no authorization. The registered,
  reviewed guard attaches subject/resource/action and freshness evidence to the
  actual request. Lookups in another resource or database do not match. Reusing
  a grant stays a warning because a freshness requirement may justify a lookup.
- Reviewed authentication and permission models use normalized Astroid source
  fingerprints. Changed implementations withhold their guarantees until
  reviewed (`just flowcheck contracts`). Registration and route options still come
  from actual configuration.
- Request-boundary and local Pydantic validation propagate through resolved
  arguments, aliases and returns. Mutation, raw branches, unchecked
  construction, unknown effects and opaque callbacks prevent redundancy claims.
  Custom validators and explicit validation options prevent the relevant
  warnings.
- Repeated reads require equivalent arguments, the same session identity and an
  earlier result still reachable by the consumer. Unknown effects, writes,
  mutation, refresh and transaction boundaries invalidate remembered reads.
  Branches are merged conservatively. Database isolation and freshness remain
  reviewer decisions.
- Provider declaration visibility, invocation lifetime and returned-object
  lifetime are separate. An uncached provider can return an existing shared
  object; a cached provider retaining a request session violates ownership.
- Execution is bounded. Dynamic registrations, general concurrent scheduling,
  arbitrary descriptors, dynamic loops, callable-class providers and queue
  frameworks are outside the modeled subset. Unknown decorators, unresolved
  effects, unawaited coroutines and budgets produce visible coverage notes.
- R9 suggests investigating consolidation; it never schedules concurrent use of
  one `AsyncSession` or promises lower cost. A warning is not an automatic rewrite.
- Matching is structural: symbol/trigger rewrites can resolve one finding and
  introduce another, and an unstaged delete plus untracked replacement can look
  new until Git recognizes the rename. Both snapshots use the installed
  dependencies; extra external provider configuration files are not copied.
- Analysis targets `app/`; repository-wide Ruff and tests cover tooling, tests
  and the native cache package.

## Validation

```sh
uv run --group flowcheck python -m pytest ../tools/flowcheck/tests
uv run --group flowcheck python ../tools/flowcheck/tests/validate_live.py
uv run --group flowcheck python ../tools/flowcheck/tests/validate_semantics_live.py
```

The suite runs serially, including its integration tests. Ordinary tests never
read the live application's source. They construct small, test-owned source
specimens; every rule in [rule_cases.py](tests/rule_cases.py) declares the
context it needs:

| Fixture | What is constructed |
| --- | --- |
| `module` | The target module and its local imports, including imports used by its variants |
| `routes` | One mounted survey route, its service, DTO and path aliases |
| `failure` | Error categories and the exception-handler/plugin/logging registrations |
| `application` | The small composition/security/lifetime specimen in `tests/fixtures/minimal` |

Rule cases call the real engine with only their rule and its declared
interactions. Snippet cases assert findings within the snippet's source span;
composition edits compare against an immutable baseline. Neither needs CLI
reports, providers or Git repositories.
Git/CLI tests opt into a committed route specimen and run only the rules their
assertions concern. Read-only query and measurement tests share immutable
indexes and derived facts. Mutation tests always get independent sources.

Unit scenarios model the optional inferred-type boundary as unknown; parsing,
annotations, name resolution, semantic execution and rule checks remain real.
Cases that need inferred receiver types declare `inferred_types=True`.
`@pytest.mark.inferred_types` integration tests run actual Pyrefly processes,
including alias inference, startup/close/restart, protocol failures and timing.
Ruff, Pyrefly and Pyright each analyse their incorrect and valid provider
scenarios together in one real invocation. Provider filtering and worker
lifecycle tests use explicit adapter boundaries; a real stdio worker test
still exercises source edits, additions, deletions and restoration.

Specimen security guarantees have separate fixed pins in
`tests/fixtures/minimal/contracts.json`. The `live_source` integration test
copies only the seven security modules needed to compare the current app
against the production contract pins. A separate composition integration
follows the real factory's local imports once and verifies mounted route
guarantees and database effects. Both kinds of integration run in the
ordinary suite; no marker is excluded by default.

[test_registry.py](tests/test_registry.py) checks rule coverage, generated
documentation and rule interactions. Further tests cover read invalidation,
custom validators, cross-module consumers, line movement, existing/resolved
findings, staged/unstaged/untracked/deleted/renamed files, ignored files,
complexity deltas, analysis failures, suppressions and project configuration.

The live scripts temporarily edit this checkout's application files, run the
same scenarios through `just flowcheck diff`, and restore the original bytes in
`finally`. Run them only when nothing else is editing those files.

Provider APIs: [Astroid](https://pylint.readthedocs.io/projects/astroid/en/stable/api/general.html),
[Grimp](https://grimp.readthedocs.io/en/stable/usage.html),
[NetworkX](https://networkx.org/documentation/stable/reference/index.html),
[Ruff](https://docs.astral.sh/ruff/rules/),
[Pyrefly](https://pyrefly.org/en/docs/error-kinds/),
[Pyright](https://github.com/microsoft/pyright/blob/main/docs/configuration.md),
[Complexipy](https://complexipy.com/api-reference/).
