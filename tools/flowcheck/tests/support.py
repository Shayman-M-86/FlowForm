"""Scenario builders shared by the rule case catalogue and the test modules.

Builders edit a small, test-owned application. Git is opt-in at the test boundary.
"""

import ast
import atexit
import shutil
import tempfile
from functools import cache
from pathlib import Path
from textwrap import dedent, indent

import pytest
from flowcheck import behaviour, hotspots
from flowcheck.project import Project
from flowcheck.rules import analyse

REPOSITORY = Path(__file__).resolve().parents[3] / "backend"
MINIMAL = Path(__file__).parent / "fixtures" / "minimal"


@cache
def template_sources(directory: Path) -> dict[str, str]:
    # Source templates are data, never imported or linted as another app package.
    return {path.relative_to(directory).as_posix().removesuffix(".txt"): path.read_text() for path in directory.rglob("*.py.txt")}


def write_sources(root: Path, sources: dict[str, str]) -> Path:
    for name, text in sources.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    (root / "app").mkdir(exist_ok=True)
    (root / "app/__init__.py").touch(exist_ok=True)
    return root


def build_app(root: Path, files: tuple[str, ...] = ()) -> Path:
    sources = template_sources(MINIMAL)
    write_sources(root, {name: sources[name] for name in files} if files else sources)
    if not files:
        for name in ("capabilities", "workers"):
            (root / f"app/{name}").mkdir(exist_ok=True)
    return root


def source_slice(root: Path, source: Path, paths, extra_sources=()) -> Path:
    """Copy requested modules and their local imports, using source only."""
    available = None if (source / "app/__init__.py").is_file() else template_sources(source)
    pending = list(paths)
    copied = {}

    def imports(text):
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Import):
                names = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module or "", *(f"{node.module}.{item.name}" for item in node.names)]
            else:
                continue
            for name in names:
                if name == "app" or name.startswith("app."):
                    path = name.replace(".", "/")
                    for candidate in (f"{path}.py", f"{path}/__init__.py"):
                        exists = (source / candidate).is_file() if available is None else candidate in available
                        if exists:
                            pending.append(candidate)

    for text in extra_sources:
        imports(text)
    while pending:
        name = pending.pop()
        if name in copied:
            continue
        text = (source / name).read_text() if available is None else available[name]
        copied[name] = text
        imports(text)
    return write_sources(root, copied)


def build_module(root: Path, target: str, sources=()) -> Path:
    """Snippet rules need only their module and imports; no application factory."""
    paths = [target] if target in template_sources(MINIMAL) else []
    source_slice(root, MINIMAL, paths, sources)
    (root / target).parent.mkdir(parents=True, exist_ok=True)
    (root / "app/__init__.py").touch(exist_ok=True)
    return root


@pytest.fixture
def app_copy(tmp_path):
    """A mounted survey route, its DTO and path types; no security internals."""
    return build_routes(tmp_path)


def build_routes(tmp_path):
    build_app(
        tmp_path,
        (
            "app/features/surveys/routes.py",
            "app/features/surveys/schemas.py",
            "app/features/surveys/service.py",
            "app/models/schema/types.py",
            "app/core/errors.py",
            "app/features/health/errors.py",
        ),
    )
    (tmp_path / "app/core/app.py").write_text(
        "from litestar import Litestar\n"
        "from app.features.surveys.routes import router\n"
        "def create_app():\n    return Litestar(route_handlers=[router])\n"
    )
    (tmp_path / "app/api").mkdir(exist_ok=True)
    for name in ("capabilities", "workers"):
        (tmp_path / f"app/{name}").mkdir(exist_ok=True)
    return tmp_path


def build_scenario(root, fixture, target="", sources=()):
    if fixture == "module":
        return build_module(root, target, sources)
    if fixture == "routes":
        return build_routes(root)
    if fixture == "application":
        return build_app(root)
    if fixture != "failure":
        raise ValueError(f"Unknown scenario fixture: {fixture}")
    build_app(
        root,
        (
            "app/core/factory_functions.py",
            "app/core/settings.py",
            "app/core/errors.py",
            "app/api/errors.py",
            "app/features/health/service.py",
        ),
    )
    (root / "app/core/app.py").write_text(
        "from litestar import Litestar\n"
        "from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin\n"
        "from app.api.errors import EXCEPTION_HANDLERS\n"
        "from app.core.settings import Settings\n"
        "from app.core.factory_functions import logging_config\n"
        "def create_app():\n"
        "    core_db = response_db = None\n"
        "    telemetry_plugins = []\n"
        "    return Litestar(\n"
        "        exception_handlers=EXCEPTION_HANDLERS,\n"
        "        plugins=[SQLAlchemyPlugin(config=[core_db, response_db]), *telemetry_plugins],\n"
        "        logging_config=logging_config(Settings()),\n"
        "    )\n"
    )
    return root


def check_rules(root: Path, *rule_ids: str):
    """Use the real engine, with only the requested rules and their interactions."""
    project = Project(root)
    try:
        return analyse(project, frozenset(rule_ids))
    finally:
        project.close()


SERVICE = "app/features/surveys/service.py"
ROUTES = "app/features/surveys/routes.py"
CONTAINER = "app/core/app.py"  # the composition root
# The key cache entry in create_app's dependencies: scenarios register
# another dependency by appending to it.
KEY_CACHE_DEPENDENCY = '"key_cache": Provide(provide_key_cache, sync_to_thread=False),'


def replace(root, path, old, new, extra=""):
    """Replace one exact snippet, failing loudly when the app has drifted."""
    file = root / path
    text = file.read_text()
    assert old in text, f"{path} no longer contains {old!r}"
    file.write_text(text.replace(old, new) + extra)


def append(root, path, source):
    file = root / path
    file.write_text(file.read_text() + "\n" + dedent(source))


def semantic_route(root, body, parameters="data: SurveyRead", extra=""):
    (root / ROUTES).write_text(
        dedent(f"""
        from litestar import Request, Router, post
        from litestar.di import NamedDependency
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.api.guards.permissions.guard import require_permission
        from app.features.surveys.schemas import SurveyRead
        from app.features.surveys import service
        from app.api.guards.permissions.permission_set import PERMISSIONS
        {extra}
        @post("/{{survey_id:int}}", opt={{"permission": PERMISSIONS.survey.view}})
        async def semantic_route({parameters}):
            {body}
        router = Router(
            path="/projects/{{project_id:int}}/surveys",
            route_handlers=[semantic_route],
            guards=[require_permission],
            tags=["Surveys"],
        )
    """)
    )


def shared_service(root, source):
    """Add a service class core constructs and provides to routes."""
    append(root, SERVICE, source)
    container = root / "app/core/app.py"
    text = container.read_text()
    edits = (
        (
            "http = httpx.AsyncClient(timeout=5, follow_redirects=False)",
            "http = httpx.AsyncClient(timeout=5, follow_redirects=False)\n    surveys = SurveyService()",
        ),
        (
            KEY_CACHE_DEPENDENCY,
            KEY_CACHE_DEPENDENCY + ' "surveys": Provide(lambda: surveys, sync_to_thread=False),',
        ),
    )
    for old, new in edits:
        # Fail loudly if the composition root changes shape, rather than silently
        # building a scenario that is never wired in.
        assert old in text, f"update shared_service: the composition root lacks {old!r}"
        text = text.replace(old, new, 1)
    container.write_text(text + "\nfrom app.features.surveys.service import SurveyService\n")


def feature_service(root, variable="survey_service", key="survey_service", register=True):
    """Add a FeatureService to the surveys service and wire it in create_app:
    constructed into ``variable`` and, when ``register``, passed to
    provide_services. Defaults are the correct wiring."""
    append(
        root,
        SERVICE,
        f"""
        from app.api.services import FeatureService
        class SurveyService(FeatureService):
            dependency_key = "{key}"
        """,
    )
    replace(
        root,
        CONTAINER,
        "http = httpx.AsyncClient(timeout=5, follow_redirects=False)",
        f"http = httpx.AsyncClient(timeout=5, follow_redirects=False)\n    {variable} = SurveyService()",
    )
    if register:
        replace(root, CONTAINER, KEY_CACHE_DEPENDENCY, KEY_CACHE_DEPENDENCY + f" **provide_services({variable}),")
    append(
        root,
        CONTAINER,
        """
        from app.core.factory_functions import provide_services
        from app.features.surveys.service import SurveyService
        """,
    )


def validation_route(
    root,
    body,
    parameters="project_id: PathProjectId, survey_id: PathSurveyId",
    extra="",
):
    source = dedent("""
        from litestar import Router, Request, get
        from litestar.params import FromPath, FromQuery, FromHeader, FromCookie
        from litestar.exceptions import ValidationException, NotFoundException
        from app.models.schema.types import PathProjectId, PathSurveyId
        from app.features.surveys.schemas import SurveyRead
        from app.features.health.errors import DatabaseUnavailableError
    """)
    source += dedent(extra) + "\n"
    source += '@get("/{survey_id:int}")\n'
    source += f"async def example({parameters}) -> dict:\n"
    source += indent(dedent(body).strip() + "\n", "    ")
    source += '\nrouter = Router("/projects/{project_id:int}/surveys", route_handlers=[example])\n'
    (root / ROUTES).write_text(source)


def path_route(root, project="PathProjectId", survey="PathSurveyId", extra="", other=""):
    project_arg = "project_id" + (f": {project}" if project else "")
    survey_arg = "survey_id" + (f": {survey}" if survey else "")
    (root / ROUTES).write_text(
        dedent(f"""
        from typing import Annotated, TypeAlias
        from litestar import Router, get
        from litestar.params import FromPath, FromQuery, FromHeader, PathParameter, QueryParameter, SkipValidation
        from app.models.schema.types import DatabaseId, PathProjectId, PathSurveyId
        {extra}
        @get("/surveys/{{survey_id:int}}")
        async def example({project_arg}, {survey_arg}{other}) -> dict:
            return {{"project": project_id, "survey": survey_id}}
        router = Router("/projects/{{project_id:int}}", route_handlers=[example])
        """)
    )


# The frozen application ------------------------------------------------------------

FROZEN = Path(__file__).parent / "fixtures" / "frozen"


def install_frozen(root: Path) -> None:
    """Install the frozen failure pipeline and readiness probe into an
    application copy, wired in as the application used to (fixtures/frozen)."""
    (root / "app/api/errors.py").write_text((FROZEN / "errors.py").read_text())
    (root / "app/features/health/service.py").write_text((FROZEN / "health_service.py").read_text())
    replace(root, "app/core/app.py", "from app.api.errors import EXCEPTION_HANDLERS", "from app.api.errors import exception_handlers")
    replace(root, "app/core/app.py", "exception_handlers=EXCEPTION_HANDLERS,", "exception_handlers=exception_handlers(),")
    composition = "app/core/app.py"
    replace(
        root,
        composition,
        "plugins=[SQLAlchemyPlugin(config=[core_db, response_db]), *telemetry_plugins],",
        "plugins=[SQLAlchemyPlugin(config=[core_db, response_db]), problem_details_plugin(), *telemetry_plugins],",
    )
    replace(
        root,
        composition,
        "from app.core.settings import Settings\n",
        "from app.api.errors import problem_details_plugin\nfrom app.core.settings import Settings\n",
    )
    # The logging configuration is built in the composition root's factory functions.
    factories = "app/core/factory_functions.py"
    replace(
        root,
        factories,
        '        # The exception handlers log failures themselves (see app/api/errors.py).\n        log_exceptions="never",\n',
        '        log_exceptions="always",\n        exception_logging_handler=log_exception,\n',
    )
    replace(
        root,
        factories,
        "from app.core.settings import Settings\n",
        "from app.api.errors import log_exception\nfrom app.core.settings import Settings\n",
    )


@cache
def frozen_repository() -> Path:
    """Test-owned composition with the frozen failure scenario, built once."""
    root = Path(tempfile.mkdtemp(prefix="flowcheck-frozen-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    build_app(root)
    install_frozen(root)
    (root / "pyproject.toml").write_text("[tool.flowcheck.hotspots.functions]\ninputs = 4\n")
    return root


@cache
def system_repository() -> Path:
    """Small relational/route specimen; copied once, never the live checkout."""
    root = Path(tempfile.mkdtemp(prefix="flowcheck-system-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    build_app(root)
    write_sources(root, template_sources(Path(__file__).parent / "fixtures/system"))
    (root / "pyproject.toml").write_text("[tool.flowcheck.hotspots.functions]\ninputs = 4\n")
    (root / "tests").mkdir()
    (root / "tests/test_permission_repository.py").write_text(
        "from app.api.guards.permissions.repository import get_grant\n"
        "async def test_permission_lookup(session, user_id, project_id):\n"
        "    await get_grant(session, user_id, project_id)\n"
    )
    return root


@cache
def measured_project(root):
    project = Project(root)
    try:
        findings = analyse(project, {"FF-C-001", "FF-R6-002"})
        return project, findings
    finally:
        project.close()


def measurements(root, command, *, fresh=False):
    """Assert measurements on one immutable specimen, not a CLI rerun per assertion."""
    project, findings = measured_project.__wrapped__(root) if fresh else measured_project(root)
    if command == "complexity":
        result = behaviour.measure(project, findings)
        for key in ("behaviours", "functions"):
            result[key].sort(key=lambda row: -row["score"])
    elif command == "hotspots":
        result = hotspots.report(project, findings)
    else:
        raise ValueError(command)
    return result
