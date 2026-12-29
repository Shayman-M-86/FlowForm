"""Symbol catalogs for the external libraries FlowForm builds on.

Data only. Checks, the project model and the semantic library models all read
these sets, so a newly recognised symbol is added in exactly one place.
FlowForm's own layers and symbols live in ``architecture.py``.
"""

import re

# Python and Pydantic value types --------------------------------------------

MODELS = frozenset({"pydantic.BaseModel", "pydantic.main.BaseModel"})
# Library symbols named like classes that are not classes. Code metrics treat
# a capitalised library name as a class without inferring into the library.
LIBRARY_NOT_CLASSES = frozenset({"pydantic.Field", "litestar.types.ASGIApp"})
# Models, errors and enums are data, never shared dependencies.
VALUE_TYPES = MODELS | {
    "builtins.BaseException",
    "builtins.Exception",
    "enum.Enum",
    "enum.IntEnum",
    "enum.StrEnum",
    "enum.Flag",
    "enum.IntFlag",
}
PYDANTIC_VALIDATORS = frozenset({"pydantic.field_validator", "pydantic.model_validator"})
GENERIC_ERRORS = frozenset(
    f"builtins.{name}"
    for name in (
        "ValueError",
        "TypeError",
        "RuntimeError",
        "AssertionError",
        "Exception",
    )
)
# Builtin calls with no effect on application objects.
PURE_BUILTINS = frozenset(
    {
        "str",
        "int",
        "bool",
        "len",
        "isinstance",
        "builtins.str",
        "builtins.int",
        "builtins.len",
        "builtins.isinstance",
    }
)
# Builtins that only compute a value from their arguments (effects.py).
PURE_FUNCTIONS = frozenset(
    f"builtins.{name}"
    for name in (
        "abs",
        "all",
        "any",
        "bool",
        "dict",
        "divmod",
        "enumerate",
        "float",
        "frozenset",
        "hash",
        "int",
        "isinstance",
        "issubclass",
        "len",
        "list",
        "max",
        "min",
        "pow",
        "range",
        "repr",
        "reversed",
        "round",
        "set",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
    )
)
PROPERTY_DECORATORS = frozenset({"builtins.property", "functools.cached_property"})
LOG_METHODS = frozenset({"debug", "info", "warning", "error", "exception", "critical", "log"})

# Database and HTTP infrastructure -------------------------------------------

POSTGRES_CONNECTIONS = frozenset({"asyncpg.Connection", "asyncpg.connection.Connection", "app.database.native.DbConnection"})
POSTGRES_QUERIES = frozenset({"fetch", "fetchrow", "fetchval", "fetchmany", "execute", "executemany", "cursor"})

ASYNC_SESSIONS = frozenset(
    {
        "sqlalchemy.ext.asyncio.AsyncSession",
        "sqlalchemy.ext.asyncio.session.AsyncSession",
    }
)
SESSION_FACTORY = "sqlalchemy.ext.asyncio.async_sessionmaker"
ENGINE_FACTORIES = frozenset(
    {
        SESSION_FACTORY,
        "sqlalchemy.ext.asyncio.create_async_engine",
        "sqlalchemy.create_engine",
    }
)
# Public names, and the defining modules the type server reports.
HTTP_CLIENTS = frozenset(
    {
        "httpx.AsyncClient",
        "httpx.Client",
        "httpx._client.AsyncClient",
        "httpx._client.Client",
    }
)
SHARED_KEY_CACHE = "flowform_cache.SharedKeyCache"
# Calls that build query objects without touching application state.
PURE_CALLS = frozenset({"sqlalchemy.text", "sqlalchemy.select"})
SESSION_OPERATIONS = frozenset(
    {
        "execute",
        "scalar",
        "scalars",
        "get",
        "flush",
        "commit",
        "rollback",
        "refresh",
        "begin",
        "close",
    }
)
# Session methods that persist changes (FF-R5-006).
SESSION_WRITES = frozenset({"flush", "commit"})
# Session methods after which remembered reads and authorization are stale.
TRANSACTION_BOUNDARIES = frozenset({"flush", "commit", "rollback", "refresh", "begin", "close"})

# Litestar ----------------------------------------------------------------------

HTTP_DECORATORS = frozenset(f"litestar.{name}" for name in ("get", "post", "put", "patch", "delete", "route", "head", "options"))
HTTP_EXCEPTIONS = frozenset(
    {
        "litestar.exceptions.HTTPException",
        "litestar.exceptions.PermissionDeniedException",
        "litestar.exceptions.NotFoundException",
    }
)
LITESTAR_APP = "litestar.Litestar"
LITESTAR_ROUTER = "litestar.Router"
LITESTAR_STATE = "litestar.datastructures.State"
LITESTAR_PROVIDE = "litestar.di.Provide"
LITESTAR_REQUEST = "litestar.Request"
FRAMEWORK_OBJECTS = frozenset(
    {
        LITESTAR_APP,
        LITESTAR_ROUTER,
        "litestar.middleware.DefineMiddleware",
        "advanced_alchemy.extensions.litestar.SQLAlchemyPlugin",
    }
)
SQLALCHEMY_PLUGIN = "advanced_alchemy.extensions.litestar.SQLAlchemyPlugin"
CONFIGURATION_PREFIXES = (
    "litestar.openapi.",
    "litestar.config.cors.",
    "litestar.logging.config.",
    "advanced_alchemy.config.",
    "advanced_alchemy.extensions.litestar.EngineConfig",
)
# Route segments such as {survey_id:int}; group 1 is the name, 2 the type.
PATH_SLOTS = re.compile(r"\{([A-Za-z_]\w*)(?::([^{}]+))?\}")
ANNOTATED = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
PARAMETER_MARKERS = {
    f"litestar.params.{name}": name
    for name in (
        "PathParameter",
        "QueryParameter",
        "HeaderParameter",
        "CookieParameter",
        "Parameter",
    )
}
PARAMETER_SOURCES = {f"litestar.params.From{name}": f"{name}Parameter" for name in ("Path", "Query", "Header", "Cookie")}
SKIP_VALIDATION = "litestar.params.SkipValidation"
SKIP_VALIDATION_MARKER = "litestar.params.SkipValidationMarker"
# Request attributes that expose raw client input.
REQUEST_FIELDS = frozenset({"path_params", "query_params", "headers", "cookies"})

# Decorators whose effects are modeled elsewhere or do not change call semantics.
TRANSPARENT_DECORATORS = HTTP_DECORATORS | {
    "typing.override",
    "contextlib.asynccontextmanager",
    "contextlib.contextmanager",
    *PROPERTY_DECORATORS,
}
