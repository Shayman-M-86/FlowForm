"""FlowForm's architecture: layers, conventions, owned symbols and paths.

This is the single description of the project's structure that both checks and
the semantic models classify against. Where code lives and who may import what
is declared in ``architecture.toml`` (file roles and the structural rules);
this module holds the semantic conventions and the path pattern language.
Changing a convention is a data change, not a change to rule code. CLAUDE.md
remains the authority; these values encode it.
"""

import re
import tomllib
from functools import cache, cached_property
from importlib.resources import files
from pathlib import PurePosixPath

# Layers ----------------------------------------------------------------------

APP = "app"
CORE = "app.core"
API = "app.api"
FEATURES = "app.features"
CAPABILITIES = "app.capabilities"
INTEGRATIONS = "app.integrations"
MODELS = "app.models"
WORKERS = "app.workers"


# Repository shape --------------------------------------------------------------
# Declared in architecture.toml: file roles, and the structural rules evaluated
# by flowcheck.constraints.

ARCHITECTURE_FILE = "architecture.toml"
DECLARED = tomllib.loads(files("flowcheck").joinpath(ARCHITECTURE_FILE).read_text())
# Every file under app/ has the role of its first matching pattern.
ROLES: tuple[tuple[str, str], ...] = tuple(DECLARED.get("roles", {}).items())
# A feature package directory.
FEATURE_PACKAGE = "app/features/*"

# Naming conventions ------------------------------------------------------------

ROUTE_MODULE_MARKER = ".routes"
REPOSITORY_PARTS = frozenset({"repository", "repositories"})
# Functions with these prefixes promise a pure transformation (FF-R4-001).
TRANSFORMATION_PREFIXES = ("normalize_", "format_", "serialize_", "parse_")
READ_PREFIXES = ("get_", "fetch_", "find_", "load_", "list_")
# Repository functions treated as reads by the semantic model.
REPOSITORY_READ_VERBS = frozenset({"get", "find", "fetch", "load", "list"})
# Call names treated as reads by the straight-line structural fallback.
STRUCTURAL_READ_NAMES = frozenset({"get", "get_grant", "fetch", "find", "load", "select", "scalar", "scalars"})
# Free functions in these packages are analysed as context-free roots.
UNBOUND_ROOT_PACKAGES = (f"{FEATURES}.", f"{CAPABILITIES}.", f"{WORKERS}.")
# Modules a tool executes directly, outside the application (FF-R8-001 roots).
ENTRY_MODULES = ("app.database.migrations.env", "app.database.seed_permissions", "app.core.submission_cleanup")

# FlowForm-owned symbols ---------------------------------------------------------

APP_FACTORY = "app.core.app.create_app"
# Feature services create_app constructs once: the base class, the class
# attribute naming the route parameter that receives the instance, and the
# function that registers instances as dependencies.
FEATURE_SERVICE = "app.api.services.FeatureService"
FEATURE_SERVICE_KEY = "dependency_key"
PROVIDE_SERVICES = "app.core.factory_functions.provide_services"
SETTINGS = "app.core.settings.Settings"
DATABASE_CONFIG = "app.database.config.DatabaseConfig"
CORE_DATABASE = "core"
AUTH = "app.api.middleware.authentication.Auth0AuthenticationMiddleware"
AUTH0_CLIENT = "app.integrations.auth0.auth0.create_auth0_client"
AUTH0_MANAGEMENT_ERRORS = "app.integrations.auth0.errors.management_errors"
AUTH0_API_ERROR = "app.integrations.auth0.errors.api_error"
GUARD = "app.api.guards.permissions.guard.PermissionGuard"
GUARD_ENTRY = "app.api.guards.permissions.guard.require_permission"
GRANT = "app.api.guards.permissions.tokens.Grant"
TOKENS_READ = "app.api.guards.permissions.tokens.PermissionTokens.read"
JWT_VERIFIER_METHOD = "app.capabilities.jwt.JWTProfile.verify"
GET_GRANT = "app.api.guards.permissions.repository.get_grant"
GET_GRANT_PARAMETERS = ("conn", "user_id", "project_id", "survey_id")
# Application-state key holding the PermissionGuard instance.
PERMISSION_GUARD_STATE = "permission_guard"
# Machine-to-machine routes: the machine client guard and its application-state key.
MACHINE_GUARD = "app.api.guards.machine.MachineClientGuard"
MACHINE_GUARD_ENTRY = "app.api.guards.machine.require_machine_scope"
MACHINE_GUARD_STATE = "machine_client_guard"
USER_GUARD_ENTRY = "app.api.guards.user.require_user"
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
PERMISSION_OPERATIONS = frozenset({"get_grant", "get_project_permissions", "read", "verify_permissions", "__call__"})

# Classification -------------------------------------------------------------------


def inside(module: str, package: str) -> bool:
    """True for ``package`` itself and every module below it."""
    return module == package or module.startswith(package + ".")


def below(module: str, package: str) -> bool:
    """True only for modules strictly below ``package``."""
    return module.startswith(package + ".")


# Path patterns -----------------------------------------------------------------
# Repository-relative: ``*`` one directory level (or part of a name), ``**`` any
# depth including none, ``{name}`` one directory level captured as ``name``, and
# a leading ``!`` excludes.

SEGMENT = re.compile(r"\{(\w+)\}|\*|\?|[^*?{]+|\{")


@cache
def compile_pattern(pattern: str) -> re.Pattern[str]:
    names: set[str] = set()
    parts = []
    segments = pattern.split("/")
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == "**":
            parts.append(".*" if last else "(?:[^/]+/)*")
            continue
        regex = ""
        for token in SEGMENT.finditer(segment):
            name, text = token.group(1), token.group(0)
            if name:
                regex += f"(?P={name})" if name in names else f"(?P<{name}>[^/]+)"
                names.add(name)
            elif text == "*":
                regex += "[^/]*"
            elif text == "?":
                regex += "[^/]"
            else:
                regex += re.escape(text)
        parts.append(regex if last else regex + "/")
    return re.compile("".join(parts))


def capture(path: str, pattern: str) -> dict[str, str] | None:
    """The ``{name}`` values if ``path`` matches ``pattern``, else None."""
    found = compile_pattern(pattern).fullmatch(path)
    return found.groupdict() if found else None


def bind(pattern: str, values: dict[str, str]) -> str:
    """``pattern`` with captured ``{name}`` values filled in."""
    for name, value in values.items():
        pattern = pattern.replace("{" + name + "}", value)
    return pattern


def matches(path: str, patterns, values: dict[str, str] | None = None) -> bool:
    """Whether a repository-relative path is selected by ``patterns``.

    A pattern starting with ``!`` excludes: the path must match at least one
    plain pattern (or there are none) and no excluding one. ``values`` fills
    in names captured elsewhere; unbound ``{name}`` matches any one level.
    """
    bound = [bind(p, values or {}) for p in patterns]
    include = [p for p in bound if not p.startswith("!")]
    exclude = [p[1:] for p in bound if p.startswith("!")]
    return (not include or any(capture(path, p) is not None for p in include)) and not any(capture(path, p) is not None for p in exclude)


def role(path: str) -> str:
    """The role of a file under app/ (``routes``, ``service``, ...), or ""."""
    return next((name for pattern, name in ROLES if matches(path, [pattern])), "")


def patterns(*roles: str) -> tuple[str, ...]:
    """The path patterns of the given roles, for a rule's ``paths=``."""
    return tuple(pattern for pattern, name in ROLES if name in roles)


# Feature business code: feature modules other than the HTTP adapter.
def feature_business_paths() -> tuple[str, ...]:
    return ("app/features/**", *(f"!{p}" for p in patterns("routes")))


def feature_package(path: str) -> str:
    """The feature directory containing ``path`` (``app/features/surveys``), or ""."""
    parts = PurePosixPath(path).parts
    candidate = "/".join(parts[:3])
    if len(parts) > 3 and matches(candidate, [FEATURE_PACKAGE]):
        return candidate
    return ""


def domain(path: str) -> str:
    """The architectural domain of a file: its feature package, else its layer
    directory (``app/api``), else ``app``."""
    if feature := feature_package(path):
        return feature
    parts = PurePosixPath(path).parts
    return "/".join(parts[:2]) if len(parts) > 2 else "/".join(parts[:1])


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
    return is_feature_business(module) or below(module, WORKERS) or below(module, CAPABILITIES)


def is_repository_module(module: str) -> bool:
    return any(part in REPOSITORY_PARTS for part in module.split("."))


def is_repository_symbol(symbol: str) -> bool:
    """A function defined in an application repository module."""
    return symbol.startswith(APP + ".") and any(part in REPOSITORY_PARTS for part in symbol.split(".")[:-1])


def is_repository_read(symbol: str) -> bool:
    leaf = symbol.rsplit(".", 1)[-1]
    return (leaf in REPOSITORY_READ_VERBS or leaf.startswith(READ_PREFIXES)) and "or_create" not in leaf


def is_integration(symbol: str) -> bool:
    return below(symbol, INTEGRATIONS)


def is_permission_operation(symbol: str) -> bool:
    return symbol.startswith(PERMISSION_MODULES) and symbol.rsplit(".", 1)[-1] in PERMISSION_OPERATIONS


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
            if (target := project.resolve(call.func)) in project.classes and not project.is_value_type(target)
        )
