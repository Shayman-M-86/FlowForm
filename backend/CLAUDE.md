# FlowForm backend

Paths and uv commands here are relative to `backend/`. From FlowForm's root,
run `just flowcheck query locate create_project` or `just flowcheck diff`.
The CLI accepts both `backend/app/...` and `app/...` and reports paths under
`app/`. See [the tool guide](../tools/flowcheck/README.md) for installation,
the reviewed contracts and the editor extension.

# Before reading code: ask a question, then query

Every lookup should answer a question the task raises ("what does `create_project` write?", "who calls `get_grant`?"), not survey a directory. FlowCheck answers most of them without reading whole files; the full list is under "Finding your way around" below, and `flowcheck query -h` shows every question.

- Where something is and what it looks like: `flowcheck query locate NAME`, `outline FILE`, `source NAME` (just that function or class, with line numbers).
- How it connects: `callers` / `callees NAME`, `path A B`, `tests NAME`.
- What it does: `effects NAME` (reads, writes, transactions, resources), `schema TABLE`, `constraints FILE` (the rules for a file).
- Reuse what you already know: do not re-read a file or rediscover a location already found.
- Do not enumerate directories or dump several files with wildcards or shell loops; read a whole file when you are about to edit it, or when it is small enough that reading it is the cheapest answer.

FlowForm uses a feature-based modular monolith built with Litestar.

The application is organized around API features, independent worker workflows, and reusable components. Each component owns its functionality, with shared abstractions introduced only when justified.

The architecture prioritizes:

- Local ownership: Keep functionality close to its primary consumer.
- Minimal abstraction: Introduce classes, factories, and additional layers only when useful.
- Explicit data access: Database operations and returned data structures should be predictable.
- Reusable components: Extract common functionality without coupling it to a particular execution environment.
- Framework conventions: Prefer Litestar's native mechanisms and performance optimizations.
A dedicated domain layer is not required.
Location: app/features/

Features represent functional areas of the API. For example, surveys manages survey operations, while projects manages project operations. Group related areas into one feature rather than one folder per resource: the current features are account, projects (projects, roles, members, invitations, survey access), subjects, surveys (surveys, versions, links, AI import), respondent, submissions and health.

Each feature owns the components necessary to implement its functionality.
Component Responsibility
routes.py Declares Litestar endpoints and delegates to services.
schemas.py Defines endpoint-specific request models (Pydantic, `...Request`) and response models (msgspec structs, `...Response`).
service.py Implements business logic and coordinates operations.
repository.py Defines database queries and persistence operations.
errors.py Defines feature-specific application errors.
dependencies.py Provides feature-specific dependency wiring when needed.
Complex features split routes, services and repositories into packages, one module per area (`routes/team.py`, `services/members.py`, `repositories/members.py`), and keep one shared `schemas.py` and `errors.py`.

Features may reuse shared models and capabilities rather than duplicating functionality.

Feature services own their business workflows and transaction coordination by default.
Location: app/api/

The API boundary owns Litestar application setup, HTTP transport, request execution, and reusable API-specific functionality.

It includes routing, dependency injection, guards, middleware, error mapping, and request execution coordination.

Each feature owns its router, route grouping, and OpenAPI tags.
`app/api/routers.py` composes the feature routers without adding feature prefixes
or tags. Routers set `path=""`; every route carries its full path. A routes module
declares the path its routes share as `ROUTE`, directly above the first route of
that group, and each route adds to it: `ROUTE = "/projects/{project_id:int}"`, then
`@get(ROUTE + "/surveys/{survey_id:int}")`. Features export declarative `Router` instances. Shared guards are
constructed by core and stored in application state; guard callables registered
on feature routers access them through the connection's application.

Litestar's native conventions and optimized mechanisms should be preferred wherever practical.
Reusable HTTP-specific functionality belongs within the API boundary, even when it has complex dependencies.

An API extension may contain its own services, repositories, caching, and dependency providers.

For example:

```ascii-tree
api/
├── guards/
│   └── permissions.py
├── execution/
│   └── coordinator.py
└── extensions/
    └── authorization/
        ├── service.py
        ├── repository.py
        ├── cache.py
        ├── tokens.py
        └── dependencies.py
```

The permission guard integrates with Litestar. The authorization extension handles permission resolution, token verification, and caching. The execution coordinator handles concurrent request execution where required.

API extensions may use shared capabilities and integrations without becoming capabilities themselves.

Distinction: API extensions are reusable within HTTP execution. Capabilities are independent of HTTP execution.
Location: app/workers/

Workers implement background, scheduled, and queue-driven workflows independently of API request execution.

They manage job processing, retries, failures, and execution-scoped resources.

Workers may reuse capabilities, repositories, and integrations but are not required to reuse API feature services.

Worker-specific workflows and queue behaviour remain within the worker boundary.
Location: app/capabilities/

Capabilities provide reusable functionality that is not exclusive to one feature or execution environment.

Examples include encryption, token signing, email delivery, and shared permission evaluation.

A capability may be a simple function, a collection of functions, or an instantiated object with configured dependencies.

Capabilities may use repositories, integrations, and other capabilities but remain independent of API and worker execution mechanisms.

A capability's core stays framework-independent. When consumers need wiring, the capability ships one thin adapter per consumer beside its core: `api.py` (Litestar lifespan and dependencies) and `worker.py`. Each adapter imports only its own mechanism, and each consumer imports only its adapter (see `app/capabilities/email/`).

Functionality is extracted into a capability when genuine reuse or architectural independence justifies it.
Locations: app/models/, app/core/errors.py, and feature-local schemas and errors.
Shared models represent reusable data structures rather than endpoint-specific API contracts.

For example, a shared SurveyDefinition may be incorporated into multiple request or response schemas without duplicating its definition.

- app/models/ contains shared, transport-independent data structures.
- Feature schemas.py defines request and response contracts. Requests are Pydantic models, validated where they enter. Responses are `msgspec.Struct`s named `...Response`, built without validation from data the application already holds, usually with `from_row` (app/models/schema/responses.py); never construct a Pydantic model to return it. A listing returns its own `PageResponse` subclass (`SubjectPageResponse`), so OpenAPI names it plainly. A survey document a route only passes on is read as text (`document_json`) and sent unparsed (`stored_document`); parse and validate a document only where the server uses it.
- app/database/models/ contains database table mappings.
Separate representations are introduced only when their responsibilities or validation requirements differ.
Errors are defined close to the component that understands them.
- core/errors.py defines the error categories (not found, conflict, rejected, unavailable) that every application error extends.
- Feature errors.py defines feature-specific errors.
- Repositories and integrations may translate recognized infrastructure failures.
- api/errors.py maps each category to an HTTP response, so new errors need no wiring.
- api/openapi.py documents each route's error responses (api/problems.py) and security (the authentication middleware's opts) in OpenAPI; routes declare neither.
- Workers determine retry or failure behaviour.
Feature services raise meaningful application errors rather than constructing HTTP responses.
Locations: Feature-local repositories, app/repositories/, and app/database/.
Repositories own explicit database queries and persistence operations.

Feature-specific queries remain within their feature. Genuinely reusable queries may be extracted into shared repositories.

Repositories return predictable, typed data structures and avoid implicit database operations such as lazy loading.

Repositories receive database sessions rather than constructing database infrastructure.

Repositories build each statement once, at import: the complete statement sits directly above the function that runs it (`get_entry` runs `_GET_ENTRY`), takes its values as named `bindparam()` placeholders, and runs with a new dict of values per call. A statement with a few shapes has one statement per shape, chosen with plain control flow. In an `UPDATE`, name a `WHERE` parameter so it is not a column of the updated table (`where_project_id`). ORM `UPDATE` and `DELETE` statements set `synchronize_session=False`, and entity `INSERT`s set `dml_strategy="orm"`. Only partial updates and the subject listing build per call, each with a FlowCheck FF-N-002 suppression. See [repository statements](../docs/project-knowledge/backend/implementation/repository-statements.md).
app/database/ manages database engines, session factories, transaction utilities, ORM mappings, and migrations.

- Engines and session factories are initialized at application startup.
- Database sessions are scoped to individual requests, jobs, or units of work.
- Feature services and worker workflows own transaction decisions by default.
- Repositories do not independently commit caller-owned transactions.
- Concurrent database tasks must not share the same SQLAlchemy AsyncSession.
- Core and response databases remain explicitly separated.
- Tables store direct relationships only. Derive a transitive one, such as a key version's project through its survey, with a join. A redundant column such as `project_id` needs an explicit reason, stated in a comment on the model: a rule the direct parent can't enforce (two parents that must share a project, or a per-project unique index), a measured performance need, partitioning, row-level security, or an independent or historical ownership relationship.
- A scoped reference is one composite foreign key, not a composite plus a single-column key to the same table. Use `ON DELETE SET NULL (column)` to clear only the nullable column. A foreign key column has the exact type of the key it references.
Session lifecycle and transaction ownership are separate responsibilities.
Location: app/integrations/

Integrations provide communication with external systems such as AWS KMS, SES, Auth0, and Redis.

They encapsulate provider-specific clients, configuration, communication, and error handling.

Integrations do not contain application business logic.

Configured clients are generally constructed during application startup and reused when safe for concurrent access.

Capabilities, features, API extensions, and workers may consume integrations.
Location: app/core/

Core owns application configuration, dependency construction, and resource lifecycle management.
FlowForm uses centralized dependency construction with Litestar dependency injection.

- Core constructs long-lived services, capabilities, and infrastructure clients at startup.
- `create_app` constructs in five fixed, labelled stages, each using only earlier ones: settings, integrations (external systems and infrastructure clients), guards, capabilities, feature services. It then assembles the Litestar app from them without constructing anything new.
- Feature services receive shared dependencies through their constructors and are reused across requests. A service instance subclasses `FeatureService` (`app/api/services.py`) and sets `dependency_key`, the route parameter name that receives it; a route declares it as `name: Service[TheService]` (no per-request type check); `create_app` holds it in a variable of that name and passes it to `provide_services`, which refuses it at startup if no variable of that name holds it.
- Litestar injects existing service instances and request-scoped resources into routes.
- Request-specific resources, such as database sessions and authorization contexts, are passed to service methods rather than stored on shared instances.
- Workers reuse shared infrastructure but manage their own execution-scoped resources.
Shared instances must be safe for concurrent use. Simple functionality may remain ordinary functions.

```python
# core/app.py (create_app): construct in dependency order, register once
encryption = Encryption(kms_client)
surveys = SurveyService(encryption)
...
dependencies={"surveys": Provide(lambda: surveys, sync_to_thread=False), ...}

# features/surveys/services/surveys.py
class SurveyService:
    def __init__(self, encryption):
        self.encryption = encryption

    async def create(self, data, db):
        ...

# features/surveys/routes/surveys.py
ROUTE = "/projects/{project_id:int}"


@post(ROUTE + "/surveys")
async def create_survey(
    data: CreateSurveyRequest,
    db: AsyncSession,
    surveys: SurveyService,
):
    return await surveys.create(data, db)
```

The surveys dependency resolves to the existing service instance through a registered Litestar provider, while db is request-scoped.

Configured dependencies are constructed once rather than repeatedly passed through unrelated layers.
Location: app/observability/

Observability provides application-wide logging, tracing, metrics, and instrumentation.

Instrumentation is initialized during application startup and shared across API and worker processes.

Features, capabilities, and workers may emit structured events or custom traces.

Sensitive information, including credentials, encryption keys, and private survey responses, must not be exposed through telemetry.
When adding functionality, place it according to its ownership and intended consumers.
Functionality Location
API business operation features/
Shared HTTP functionality api/
Complex reusable API behaviour api/extensions/
Background workflow workers/
Reusable application functionality capabilities/
Feature-specific database query Feature repository
Shared database query repositories/
Shared data structure models/
External provider communication integrations/
Database infrastructure database/
Dependency construction and configuration core/
Application instrumentation observability/
Final convention: Organize code by responsibility and ownership. Keep implementation local by default, share functionality when justified, and avoid abstractions that do not provide practical value.

## Equivalent components, equivalent contracts

- A route handler calls its own feature's service: module functions, or methods on an injected service instance when the service holds shared dependencies. It does not call repositories, run session operations or open transactions, or reach into guards or other features (FlowCheck FF-R3-017).
- Service and repository functions take their parameters in one order: session, acting user, resource ids, data (FlowCheck FF-N-001).

## Implementation principles

FlowForm prioritizes simple, direct implementations with predictable contracts and minimal defensive code.

**Boundary validation:** External data is validated and converted into typed structures when entering the application. Internal components trust these established contracts without repeating type checks or null validation.

**Exception propagation:** Exceptions propagate naturally. Catch exceptions only when recovery, meaningful translation, or cleanup is necessary. Expected application errors are mapped to HTTP responses centrally, while unexpected errors remain distinguishable from expected failures.

**Typed interfaces:** Functions and services expose clear input and output types. Prefer typed models and explicit return contracts over unstructured dictionaries, optional values, and defensive runtime inspection.

**Direct implementation:** Prefer ordinary functions, straightforward control flow, and existing framework mechanisms. Introduce additional layers, wrappers, protocols, factories, or helpers only when they provide a concrete benefit.

**Eliminate complexity:** When implementation becomes repetitive or defensive, reconsider the underlying contracts and component responsibilities before introducing more code. Prefer removing the cause of complexity over hiding it behind abstractions.

**Architectural freedom:** Existing implementation patterns are not constraints. Refactor or replace them when a simpler design better satisfies the architecture.

## Checking your work

For changes to the application (`app/`, `tests/`):

```bash
uv run --locked pytest                      # application tests
bash scripts/run-checks.sh lint format types
flowcheck check    # architecture and complexity findings
flowcheck diff     # only the findings your change introduces
flowcheck suggest  # optional improvements (modern Python, ...); never failures
```

Run FlowCheck's own suite (`uv run --locked pytest ../tools/flowcheck/tests`, several minutes) only when `../tools/flowcheck/` changes.

To compare against the code before your change, use `flowcheck diff`, `git diff`, or a separate checkout (`git worktree add /tmp/baseline HEAD`). Never `git stash` the working tree to get a baseline: other sessions and editors share it, and stashing hides their uncommitted work while it is stashed.

## Finding your way around: `flowcheck query`

Before reading files to work out how code connects, ask FlowCheck. Every answer gives `file:line` locations; add `--json` for structured output and `-h` on any question for its options and examples.

```bash
flowcheck query locate log_failure            # where it is: file, lines, signature
flowcheck query outline app/api/errors.py     # a file's functions and classes with lines
flowcheck query callers get_grant             # who calls it, with call-site lines
flowcheck query path create_app log_failure   # how one thing reaches another
flowcheck query graph app/api/errors.py --direction both
flowcheck query inputs get_grant              # what a result depends on
flowcheck query behaviour failure             # what a route or failure runs
flowcheck query metrics get_grant             # measurements against limits, explained
flowcheck query constraints app/features/surveys/routes/surveys.py  # import rules for a file
flowcheck query source PermissionGuard.__call__   # one symbol's source, with line numbers
flowcheck query tests get_grant                   # the tests that exercise it
flowcheck query effects app/features/projects/services/projects.py  # reads, writes, transactions, resources
flowcheck query schema projects                   # a table's columns, identities and users
flowcheck query tokens app/features --by-file     # semantic-token totals (no docstrings/comments); app, dir, file, symbol or FILE:LINE
```
