# flowcheck

Deterministic, architecture-aware static analysis of FlowForm's `app/`, based on
[Claude.md](../../Claude.md) and the
[analysis brief](../../docs/AI%20code%20quality%20tooling/context.md). It is
development tooling: the API does not import it or need its dependencies. It
never imports or runs application code, calls an AI model, opens a database, or
profiles runtime behaviour.

## Run

From the repository root:

```sh
uv sync --locked --group flowcheck
uv run --group flowcheck flowcheck check                 # every finding in app/
uv run --group flowcheck flowcheck diff                  # only what this change introduces
uv run --group flowcheck flowcheck diff --base main --format json
uv run --group flowcheck flowcheck graph --format json   # semantic execution graph
uv run --group flowcheck flowcheck contracts             # reviewed security models
uv run --group flowcheck flowcheck rules                 # the rule registry as a table
```

`diff` compares the final working tree (staged, unstaged and relevant untracked
Python files) against HEAD or `--base`. `--base main` uses that commit's tree,
not an implicit merge base; ignored files are excluded. Use `--root
/absolute/path/to/FlowForm-New-API` when running elsewhere.

Astroid, Grimp and Complexipy always run. Ruff and Pyright run by default, in
parallel, and keep their own diagnostic identifiers. For focused investigation
use `--providers none`, `--providers ruff` or `--providers pyright`.

Pyright uses the Python environment running flowcheck for both snapshots, so
install the API dependencies there. The Pyright distribution needs Node.js and
may download it when unavailable; after that, analysis needs no network access.
JSON output records the provider versions used.

## Rules

<!-- flowcheck:rules:start -->
| Rule | Root cause | Detection | Severity |
| --- | --- | --- | --- |
| `FF-R1-001` | R1 | Three or more unchanged forwarding functions in a resolved call chain; decorated functions and route entry points are excluded | Warning |
| `FF-R2-001` | R2 | Known HTTP/database infrastructure constructors, or application services constructed by core, created inside feature business operations, capabilities, or workers. Models, errors and enums are values and never count | Error |
| `FF-R2-002` | R2 | A core-constructed shared class stores a typed `AsyncSession` method parameter on itself | Error |
| `FF-R2-003` | R2 | An application-owned object retains execution-scoped resources or context through calls, fields or container aliases | Error for sessions/connections; warning for identity/authorization data |
| `FF-R2-004` | R2 | A cached provider retains an execution-scoped resource in its returned object graph | Error |
| `FF-R2-005` | R2 | A worker-local `SharedKeyCache` is constructed outside a lifespan | Error |
| `FF-R3-001` | R3 | Capabilities import API/worker/HTTP mechanisms; integrations import API/features/workers; shared models import API/features/workers/HTTP mechanisms | Error |
| `FF-R3-002` | R3 | Feature business logic calls permission resolution or verification in the existing API permission modules | Error |
| `FF-R3-003` | R3 | A repository commits a typed caller-provided `AsyncSession` | Error |
| `FF-R3-004` | R3 | Feature business logic constructs a recognized Litestar HTTP exception | Error |
| `FF-R3-005` | R3 | A mounted route guards request input and explicitly raises a generic built-in exception | Error |
| `FF-R4-001` | R4 | A normalization, formatting, serialization or parsing helper discards a database/external-operation result, directly or through resolved local calls | Warning |
| `FF-R5-001` | R5 | The same model guarantee reaches validation through all modeled invocations, including across calls | Warning |
| `FF-R5-002` | R5 | A core permission lookup matches the guarded request's established subject/resource scope | Warning |
| `FF-R5-004` | R5 | A mounted route declares a permission without an attached guard | Error |
| `FF-R5-005` | R5 | A consumed path parameter lacks an effective Litestar path annotation, uses another source marker, or skips validation | Error |
| `FF-R6-001` | R6 | Equivalent repository retrieval repeats while its earlier result remains available, including across calls | Warning |
| `FF-R7-001` | R7 | A locally constructed Pydantic model is dumped to a dictionary and fed into another model | Warning |
| `FF-R9-001` | R9 | At least three distinct adjacent repository reads use the same simple inputs, suggesting possible query consolidation | Warning |
| `FF-S-001` | — | An inline suppression has no reason or names an unknown rule; it is not applied | Warning |
| `FF-S-002` | — | An inline suppression no longer matches any finding | Warning |
<!-- flowcheck:rules:end -->

Provider diagnostics keep their own identifiers:

| Rule | Root cause | Detection | Severity |
| --- | --- | --- | --- |
| `ruff/…` | — | The repository's own Ruff selection | Error, from Ruff |
| `ruff/TRY203`, `ruff/C4…`, `ruff/PIE…` | R8 / R7 / — | Rules flowcheck adds to the repository selection: useless re-raise, unnecessary comprehensions, misc. smells | Warning, from Ruff |
| `pyright/…` | — | Ordinary type errors | Error, from Pyright |
| `pyright/reportUnnecessaryIsInstance`, `reportUnnecessaryComparison`, `reportUnnecessaryCast` | R5 | Redundant checks or casts established by the type system | Warning, from Pyright |
| `pyright/reportUnreachable` | R8 | Unreachable implementation | Warning, from Pyright |

Errors are enforced architectural rules or provider errors; suspected
inefficiencies stay warnings. Conventional findings without a reliable mapping
have `root_cause: null`; flowcheck does not invent causes for lint or type errors
and does not reimplement checks the providers already own.

The lifecycle rules encode FlowForm's centralized construction convention:
constructing a DTO inside a service is normal, constructing `httpx.AsyncClient`
there is not. Native Litestar route-to-service delegation is normal too.

## Adapting rules to the project

Claude.md allows the architecture to evolve, so the rules are constraints the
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
Provider findings can be suppressed the same way, although Ruff's `# noqa` and
Pyright's `# pyright: ignore` keep working as usual.

**The whole project.** Add a section to the root `pyproject.toml`:

```toml
[tool.flowcheck]
warn = ["FF-R3-004"]    # report, but never block
ignore = ["FF-R9-001"]  # do not report
```

Unknown rule ids are a configuration error (exit 2) rather than a silent no-op.
Changing this configuration makes `diff` analyse the full application.

**Security models.** Authentication and guard guarantees come from reviewed
models pinned by source hash (see [Guarantees and limits](#guarantees-and-limits)).
Changing that code never blocks: the guarantees are withheld and a coverage note
appears. `flowcheck contracts` shows which models changed and prints each new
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
`complete: false` with source-located reasons. `flowcheck graph --format json`
exposes contexts, call/binding/injection edges, parameter and result facts,
symbolic identities, lifecycle owners, database identity, operations and
unresolved sites. Identities contain no runtime user data. An incomplete graph
is not a proof of clean code.

Complexipy supplies cognitive complexity. Supplementary counts report redundant
operations, architectural violations and potentially unnecessary abstractions.
No combined quality score is calculated.

## How it works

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

### Layout

| Layer | Modules | Owns |
| --- | --- | --- |
| Rules | [registry.py](src/flowcheck/registry.py), [checks/](src/flowcheck/checks/) | Rule metadata and checks, one module per root cause |
| Engine | [engine.py](src/flowcheck/engine.py), [sites.py](src/flowcheck/sites.py) | Visiting subjects, building diagnostics, rule interactions |
| Vocabulary | [architecture.py](src/flowcheck/architecture.py), [vocabulary.py](src/flowcheck/vocabulary.py) | FlowForm layers, boundaries and symbols; library symbol catalogs |
| Facts | [project.py](src/flowcheck/project.py), [parameters.py](src/flowcheck/parameters.py), [syntax.py](src/flowcheck/syntax.py) | Astroid/Grimp project model and shared syntax helpers |
| Semantic model | [semantic/](src/flowcheck/semantic/) | Interpreter, call models, FlowForm composition, security contracts |
| Policy and output | [policy.py](src/flowcheck/policy.py), [providers.py](src/flowcheck/providers.py), [cli.py](src/flowcheck/cli.py), [git.py](src/flowcheck/git.py) | Suppressions, configuration, Ruff/Pyright, metrics, diff |

The engine visits imports, functions, their calls, mounted handlers and
semantic event groups once each, and hands every subject to the checks that
subscribed to it. It turns each hit into a diagnostic from the rule's declared
metadata, then applies declared interactions: a rule that `supersedes` another
removes that rule's finding at the same line, and a primary check replaces a
`fallback` check's identical finding (for example, semantic FF-R6-001 over the
straight-line scan).

## Adding or changing a rule

1. **Vocabulary first.** If the rule needs a new symbol, layer or convention,
   add it to [vocabulary.py](src/flowcheck/vocabulary.py) (third-party symbols)
   or [architecture.py](src/flowcheck/architecture.py) (FlowForm layers,
   boundaries and owned symbols). A new import boundary is only a
   `Boundary(...)` entry; FF-R3-001 enforces it with no code change.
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
   | `ImportSite` | one resolved import statement | dependency boundaries |
   | `FunctionSite` | each function | shape of a function body |
   | `CallSite` | each direct call with its resolved target | forbidden calls or constructions |
   | `Handler` | each actually mounted route with its full path and parameters | request-boundary rules |
   | `EventKind.X` | the semantic events of kind X at one line and target, one per modeled invocation | cross-call data flow and lifetimes |

   `hit(node, *evidence, message=..., suggestion=..., severity=...)` overrides
   the declared defaults for one finding; a lower severity also lowers the
   confidence. `ctx.project`, `ctx.arch`, `ctx.execution` and `ctx.memo(...)`
   share facts between checks. Use `fallback=True` for a structural check that
   only covers code the semantic model cannot reach, and `supersedes=(...)` when
   one rule's proof makes another rule's report redundant.
3. **Need a new semantic fact?** Add an `EventKind`, and record it from a call
   model (`@CALLS.symbol(...)`, `@CALLS.method(...)` in
   [semantic/libraries.py](src/flowcheck/semantic/libraries.py)) or from
   [semantic/flowform.py](src/flowcheck/semantic/flowform.py). Record what
   happened and in which context, never whether it is allowed.
4. **Add a case** to [tests/rule_cases.py](tests/rule_cases.py): an incorrect
   variant plus corrected and justified variants. Then regenerate the table
   above with `flowcheck rules` and paste it between the markers.

`tests/test_registry.py` fails when a rule lacks a check or a case, or when the
table is out of date. Configuration, suppressions, metrics, JSON output and the
editor integration pick up a declared rule automatically.

`diff` reads immutable temporary snapshots without changing the index, branch
or checkout, and analyses both revisions in full before selecting scope. Scope
includes transitive imports and consumers in either revision, so a change can
introduce a finding in an unchanged caller. A root provider configuration or
`Claude.md` change selects the whole application. Findings are matched as a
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
  reviewed (`flowcheck contracts`). Registration and route options still come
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
uv run --group flowcheck python -m pytest packages/flowcheck/tests
uv run --group flowcheck python packages/flowcheck/tests/validate_live.py
uv run --group flowcheck python packages/flowcheck/tests/validate_semantics_live.py
```

The tests copy the actual application, preserve its routing and guard
composition, and initialize an isolated Git repository. Every rule has a case in
[rule_cases.py](tests/rule_cases.py): a deliberately incorrect implementation
must introduce the finding through `flowcheck diff`, and its correction and a
justified variant must not. [test_registry.py](tests/test_registry.py) checks
the registry, the generated documentation and the engine's rule interactions. Further tests cover
read invalidation, custom validators, cross-module consumers, line movement,
existing/resolved findings, staged/unstaged/untracked/deleted/renamed files,
ignored files, complexity deltas, analysis failures, suppressions and project
configuration.

The live scripts temporarily edit this checkout's application files, run the
same scenarios through `flowcheck diff`, and restore the original bytes in
`finally`. Run them only when nothing else is editing those files.

Provider APIs: [Astroid](https://pylint.readthedocs.io/projects/astroid/en/stable/api/general.html),
[Grimp](https://grimp.readthedocs.io/en/stable/usage.html),
[Pyright](https://github.com/microsoft/pyright/blob/main/docs/configuration.md),
[Complexipy](https://complexipy.com/api-reference/).
