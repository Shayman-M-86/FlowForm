---
title: "Semantic data flow and dependency lifetime analysis"
aliases: ["Semantic data flow and dependency lifetime analysis"]
document_type: reference
status: draft
authority: working
verified_evidence_digest: null
last_edited: 2026-12-30
tags: [backend]
related_code: []
change_triggers: []
related_docs: ["Engineering ideas"]
---

# Semantic data flow and dependency lifetime analysis

> Historical design notes. Use the [FlowCheck guide](../../../tools/flowcheck/README.md) for supported rules, providers and commands.

Status: a shared FlowForm-specific execution layer is implemented in Flowcheck.
It uses existing Astroid trees and symbols, without an external data-flow
dependency or application type changes. The contracts below describe the
foundation and acceptance criteria for extending it.

## Implemented foundation

`semantic/execution.py` evaluates supported source patterns into symbolic
objects and path states. Library and framework calls are modeled by registered
call models (`semantic/calls.py`, `semantic/libraries.py`). String values fold
through `+` and through f-strings whose parts are constants or names bound to
constants, so a route path written as `ROUTE + "/members"` resolves to its full
path; an f-string with a call, conversion or format spec stays unknown.
`semantic/flowform.py` derives contexts and bindings from `create_app`,
coordinator builders, registered lifespans, routers, middleware, guards,
`Provide` declarations and Advanced Alchemy configuration. `semantic/model.py`
holds shared graph records, including the typed `EventKind` facts. The
interpreter records only facts with their execution lifetime and phase; the
checks in `checks/` subscribe to event kinds and decide what is a violation.

The consumers detect cross-call model revalidation and equivalent reads,
indirect resource retention, cached providers capturing execution-scoped
resources, worker-cache construction outside its lifespan, matching permission
retrieval after a guard, and declared permissions without a mounted guard.
Structural checks and independent Ruff/Pyright providers remain available.

Retaining sessions or connections beyond their execution lifetime is an error.
Retaining identity or authorization data in a shared object is a warning because
an intentional keyed cache can be valid. A globally cached dependency provider
capturing request-specific data remains an error.

```sh
uv run --group flowcheck flowcheck graph --format json
uv run --group flowcheck flowcheck check --format json
uv run --group flowcheck flowcheck diff --format json
```

The graph exposes contexts, source locations, call/binding/injection edges,
parameter and result facts, symbolic identities, validation proofs, resource
lifetimes and owners, database identities, and operation observations. App-level
provider visibility, request-time invocation and an application-owned return value
are separate facts. Core and response sessions have distinct identities.

Aliases through arguments, returns, fields, dictionaries, ordinary closures and
awaited helpers preserve identities. Branches and successful returns merge
conservatively; validation consumers require the same schema guarantee in every
modeled invocation. Unknown mutations, writes and transaction boundaries
invalidate relevant facts. Service parameter annotations alone establish no
validation or authorization.

Authentication and guard success use reviewed postcondition models of the
existing FlowForm implementations. Their normalized Astroid source hashes are
recorded in `semantic/contracts.py`; comments and formatting do not affect them. A changed
implementation withholds its old guarantees and reports the affected contract
until reviewed. `flowcheck contracts` lists each contract's status and prints the
current hash of a changed one, ready to record after review. Registration, route options and resource bindings still come
from actual application configuration.

Execution is bounded at 12 nested frames, 32 simultaneous branch outcomes and
2,500 function invocations. Recursion, unresolved calls/decorators, escaped
callbacks and unsupported syntax produce source-located coverage notes.
`check` and `diff` report coverage separately; `graph` exposes details. Current
telemetry and other external operations include unresolved effects, so complete
whole-program semantics are not claimed.

Dynamic registrations, general concurrent scheduling, arbitrary descriptors,
dynamic loops, callable-class dependency providers and queue frameworks are not
modeled. Explicit worker `__main__` runners are supported. Cross-function model
conversions and broader operation consolidation remain extensions for consumers
of this graph. The acceptance matrix below includes future as well as supported
cases.

## Shared analysis foundation

R2 dependency lifetime analysis is an explicit capability alongside semantic
guarantee propagation. Both need the same resolved call graph, control-flow
edges, argument/return bindings, object identities, aliases, storage effects,
and function summaries. Astroid should retain source/symbol ownership and Grimp
should retain module relationships. The bounded Astroid pass owns call/return
flow for supported patterns; it does not attempt fixed-point inference for
arbitrary Python.

The application model provides concrete facts about FlowForm and Litestar.
Avoid separate engines for sessions, DTOs and authorization, or a configuration
language for expressing arbitrary architectures. The same fact transport should
carry different properties, with the correct join and invalidation behavior for
each property. Conventional lint and type checks remain with Ruff and Pyright.

## Dependency lifetime facts

For each modeled resource, record its construction site and stage, owning
execution context, origin object, aliases, and locations retaining it. For an
injected parameter, also record the effective provider and the binding path from
the application/router/controller/handler declaration to the consumer. Unknown
origins remain unknown.

Keep three independent concepts:

| Concept | Question |
| --- | --- |
| Declaration visibility | Which routes can resolve this dependency, including nearer-scope overrides? |
| Provider invocation and caching | When does this `Provide` instance run, and does it retain its first result? |
| Resource ownership and validity | Which application, request or job owns the returned object, and when is it closed or invalidated? |

[Litestar documents](https://docs.litestar.dev/latest/usage/dependency-injection.html#the-provide-class)
that providers are resolved once per request even with `use_cache=False`.
`use_cache=True` memoizes the provider's first result without comparing later
arguments. App-level declaration visibility therefore does not establish an
application lifetime. A provider returning an existing application-state object
can return the same long-lived resource without provider caching.

This distinction already matters in FlowForm:

| Resource | Current origin and ownership | Evidence |
| --- | --- | --- |
| HTTP client | Created during application construction and closed through the registered lifespan | `create_app` constructs `http`; `http_lifespan` closes it |
| Key-cache handle | Opened in each worker's application lifespan and retained on app state | `key_cache_lifespan` assigns `app.state.key_cache` |
| Injected key cache | The provider runs per request but returns the existing app-state handle | `create_app` registers uncached `Provide(provide_key_cache)`; provider returns `state.key_cache` |
| Core/response engines and session factories | Application infrastructure owned by the SQLAlchemy plugin | `database_configs`, engine setup in `create_app`, plugin lifecycle |
| Core/response sessions | Request-owned sessions retained in the connection scope and cleaned up by the plugin | Named plugin dependency keys and installed `SQLAlchemyAsyncConfig.provide_session` |
| Guard's own database session | Opened inside the permission lookup branch and closed at context exit | `PermissionGuard.__call__` uses `async with self.sessions()` |
| Authenticated identity and authorization context | Specific to the current authenticated request | Authentication middleware and permission guard state assignments |

These facts were checked against application source and the installed Litestar
and Advanced Alchemy implementations. Core and response database identities
must remain distinct even though both resources have type `AsyncSession`.

Duration alone is insufficient. The key-cache handle must be opened after fork
in the worker lifespan; constructing it during an application factory used by
preloading can violate its process contract even though both are long-lived
stages. Sessions may have equal durations while belonging to incompatible
requests, jobs or concurrent tasks. Track the owner identity and stage instead
of assigning only a global numeric lifetime rank.

Required transport includes positional/keyword/default arguments, bound
receivers, returns, closures and captures, fields, ordinary containers, and
aliases to the same object. A nested helper receiving an unannotated value still
needs its caller's origin fact. A cached provider capturing a request session
must be distinguished from a provider returning a shared service that consumes
the session only during a method call.

The analysis should explain the full retention path: request provider -> route
parameter -> helper argument -> container/object field -> application owner.
Copying a value, returning a value and retaining an owned resource are different
operations. Deliberate keyed caches, detached data and unknown storage policies
need their own valid contracts; they cannot all be classified as unsafe merely
because data originated in a request.

## Semantic guarantee facts

A guarantee identifies its subject object or data version, predicate, source
operation, scope and invalidating effects. An authorization fact additionally
binds authenticated subject, action, project/survey resource and freshness policy.
A Pydantic fact identifies the actual schema, validation options and resulting
object, including custom validators and unchecked construction paths.

Join rules must fit the question:

- Lifetime escape asks whether any modeled path can retain a shorter-lived
  resource in an incompatible owner. A may-flow analysis can support that claim.
- Redundant checking asks whether every path reaching a check already establishes
  the same still-valid predicate. Merge guarantees by intersection, or equivalently
  track possible missing/invalid states and prove their absence only with complete
  modeling. The existence of one validated path is insufficient.

Mutation through aliases, unknown write effects, transaction/freshness boundaries,
unchecked model construction and replaced values invalidate appropriate facts.
An unknown callee must not preserve a guarantee merely because its name sounds
read-only. Exception exits also matter: a validator that raises establishes its
postcondition only on success. A caller catching that exception and continuing
with raw input does not inherit the successful postcondition.

FlowForm has several deliberately separate authorization contracts:

1. SDK JWT verification establishes configured signature, issuer, audience and
   expiry checks. The middleware separately validates a nonempty string `sub`.
2. A decoded permission token contains a typed grant; the guard still checks
   the authenticated subject and exact project/survey resource.
3. Guard success additionally establishes that the required action is allowed.
   Its `fresh` route option controls whether cached permission data may be used.
4. A later permission lookup is redundant only if the same action/resource and
   required freshness are already guaranteed. Another resource, a different
   action or a required freshness change can make the lookup necessary.

Neither a class name beginning with `Verified` nor a `Grant` annotation proves
these facts. Route composition, middleware registration and guard execution
must establish them on all relevant entry paths. API feature services can also
be called by other entry points; a guarded HTTP caller alone cannot establish
an unconditional service-entry guarantee.

## Operational summaries and evidence

Use resolved summaries to expose database/external operations behind helper
calls, associate returned data with its source query, and identify mutation or
unknown effects. Repeated retrieval requires equivalent arguments, the same
database/session context, a still-available result and compatible freshness.
This should work across helper calls without treating every intervening call as
an automatic barrier or assuming every helper is pure.

Every semantic diagnostic needs a path of source locations from fact
establishment through argument/return/alias bindings to the redundant operation
or invalid retention. Each step should explain the property preserved or
invalidated. Existing CLI rule/root-cause/severity/confidence/action fields and
Git comparison should consume those diagnostics without an additional AI or
runtime dependency.

Completeness is separate from findings. Report unsupported syntax, unresolved
calls affecting a fact, missing framework models, truncated call graphs and
solver limits. Solver completion only describes the graph it received. A partial
analysis cannot turn an unknown contract into a confirmed violation or a proven
redundancy.

## Acceptance cases

| Family | Required positive example | Required justified or invalidating counterpart |
| --- | --- | --- |
| Nested DI | Uncached request session captured by a cached shared dependency | Shared app-state service returned by an uncached provider |
| Declaration overrides | Route override changes the effective session origin | App-level visibility alone does not imply a shared resource |
| Indirect retention | Session passed through helpers and stored through an alias on a shared object | Session used locally and released before its owner ends |
| Async and cleanup | Alias/return propagation preserves request ownership across awaited helpers | Generator/context exit ends resource validity; later escape/use cannot inherit validity |
| Construction stage | Shared client recreated from settings for each request | Startup-owned client reused; per-request values and worker job resources remain legitimate |
| Model guarantees | Validated DTO forwarded through helpers and rechecked downstream | Raw branch, alias mutation, custom validator requirement or unknown mutation invalidates redundancy |
| JWT and authorization | Same established subject/action/resource/freshness reaches a duplicate lookup | Unchecked subject, different resource/action, fresh lookup or unguarded entry path |
| Repeated reads | Equivalent query result remains valid and available through helpers | Different database, writes, transaction boundary or required reread |

For each supported behavior, require incorrect, corrected, justified and
Git-introduced variants against the actual application, including affected
unchanged callers. Retain smaller fixtures to isolate failures. Do not enable
production diagnostics until the relevant call binding, transport, join,
invalidation and framework-contract cases pass.
