"""FlowForm's architecture: layers, boundaries, conventions and owned symbols.

This is the single description of the project's structure that both checks and
the semantic models classify against. Changing a convention (a new layer, a new
boundary, a renamed guard) is a data change here, not a change to rule code.
Claude.md remains the authority; these values encode it.
"""

from dataclasses import dataclass
from functools import cached_property

# Layers ----------------------------------------------------------------------

APP = "app"
CORE = "app.core"
API = "app.api"
FEATURES = "app.features"
CAPABILITIES = "app.capabilities"
INTEGRATIONS = "app.integrations"
MODELS = "app.models"
WORKERS = "app.workers"


@dataclass(frozen=True)
class Boundary:
    """Submodules of ``layer`` must not import any of ``forbids`` (FF-R3-001)."""

    layer: str
    forbids: tuple[str, ...]


BOUNDARIES = (
    Boundary(CAPABILITIES, (API, WORKERS, "litestar")),
    Boundary(INTEGRATIONS, (FEATURES, API, WORKERS)),
    Boundary(MODELS, (API, FEATURES, WORKERS, "litestar")),
)

# Naming conventions ------------------------------------------------------------

ROUTE_MODULE_MARKER = ".routes"
REPOSITORY_PARTS = frozenset({"repository", "repositories"})
# Functions with these prefixes promise a pure transformation (FF-R4-001).
TRANSFORMATION_PREFIXES = ("normalize_", "format_", "serialize_", "parse_")
READ_PREFIXES = ("get_", "fetch_", "find_", "load_")
# Repository functions treated as reads by the semantic model.
REPOSITORY_READ_VERBS = frozenset({"get", "find", "fetch", "load"})
# Call names treated as reads by the straight-line structural fallback.
STRUCTURAL_READ_NAMES = frozenset(
    {"get", "get_grant", "fetch", "find", "load", "select", "scalar", "scalars"}
)
# Free functions in these packages are analysed as context-free roots.
UNBOUND_ROOT_PACKAGES = (f"{FEATURES}.", f"{CAPABILITIES}.", f"{WORKERS}.")
# Modules a tool executes directly, outside the application (FF-R8-001 roots).
ENTRY_MODULES = ("app.database.migrations.env",)  # Alembic

# FlowForm-owned symbols ---------------------------------------------------------

APP_FACTORY = "app.core.app.create_app"
SETTINGS = "app.core.settings.Settings"
DATABASE_CONFIG = "app.database.config.DatabaseConfig"
CORE_DATABASE = "core"
AUTH = "app.api.middleware.authentication.Auth0AuthenticationMiddleware"
AUTH0_CLIENT = "app.integrations.auth0.auth0.create_auth0_client"
GUARD = "app.api.guards.permissions.guard.PermissionGuard"
GUARD_ENTRY = "app.api.guards.permissions.guard.require_permission"
GRANT = "app.api.guards.permissions.tokens.Grant"
TOKENS_READ = "app.api.guards.permissions.tokens.read"
GET_GRANT = "app.api.guards.permissions.repository.get_grant"
GET_GRANT_PARAMETERS = ("session", "auth0_user_id", "project_id", "survey_id")
# Application-state key holding the PermissionGuard instance.
PERMISSION_GUARD_STATE = "permission_guard"
# Path parameters the reviewed guard reads to scope a grant.
GUARD_RESOURCE_PARAMETERS = ("project_id", "survey_id")
# Authentication middleware exclusion the reviewed model supports.
AUTH_EXCLUSION = r"^/schema(?:/|$)"
SCHEMA_PATH = "/schema"
# API modules owning request authorization, and the calls that perform it.
PERMISSION_MODULES = (
    "app.api.guards.permissions.",
    "app.api.extensions.authorization.",
)
PERMISSION_OPERATIONS = frozenset(
    {"get_grant", "read", "verify_permissions", "__call__"}
)

# Classification -------------------------------------------------------------------


def inside(module: str, package: str) -> bool:
    """True for ``package`` itself and every module below it."""
    return module == package or module.startswith(package + ".")


def below(module: str, package: str) -> bool:
    """True only for modules strictly below ``package``."""
    return module.startswith(package + ".")


def feature_of(module: str) -> str:
    """The feature package owning ``module`` (``app.features.surveys``), or ""."""
    if not below(module, FEATURES):
        return ""
    return ".".join(module.split(".")[:3])


def is_route_module(module: str) -> bool:
    return ROUTE_MODULE_MARKER in module


def is_feature_business(module: str) -> bool:
    """Feature services and helpers; route modules are the HTTP adapter."""
    return below(module, FEATURES) and not is_route_module(module)


def is_runtime_business(module: str) -> bool:
    """Code that runs per request or job and must receive shared dependencies."""
    return (
        is_feature_business(module)
        or below(module, WORKERS)
        or below(module, CAPABILITIES)
    )


def is_repository_module(module: str) -> bool:
    return any(part in REPOSITORY_PARTS for part in module.split("."))


def is_repository_symbol(symbol: str) -> bool:
    """A function defined in an application repository module."""
    return symbol.startswith(APP + ".") and any(
        part in REPOSITORY_PARTS for part in symbol.split(".")[:-1]
    )


def is_repository_read(symbol: str) -> bool:
    leaf = symbol.rsplit(".", 1)[-1]
    return (
        leaf in REPOSITORY_READ_VERBS or leaf.startswith(READ_PREFIXES)
    ) and "or_create" not in leaf


def is_integration(symbol: str) -> bool:
    return below(symbol, INTEGRATIONS)


def is_permission_operation(symbol: str) -> bool:
    return (
        symbol.startswith(PERMISSION_MODULES)
        and symbol.rsplit(".", 1)[-1] in PERMISSION_OPERATIONS
    )


def boundary(module: str) -> Boundary | None:
    return next((item for item in BOUNDARIES if below(module, item.layer)), None)


class Architecture:
    """Project-derived architectural facts, computed once per analysis."""

    def __init__(self, project):
        self.project = project

    @cached_property
    def startup_classes(self) -> frozenset[str]:
        """Application classes constructed by core/: long-lived shared objects.

        Identified by real startup construction, not a suffix such as Service.
        Errors, enums and models that core happens to construct are values.
        """
        project = self.project
        return frozenset(
            target
            for name, calls in project.calls.items()
            if below(name, CORE)
            for call in calls
            if (target := project.resolve(call.func)) in project.classes
            and not project.is_value_type(target)
        )
