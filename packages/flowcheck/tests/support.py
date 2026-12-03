"""Scenario builders shared by the rule case catalogue and the test modules.

Each builder edits a copy of the real application in place.
"""

import atexit
import shutil
import tempfile
from functools import cache
from pathlib import Path
from textwrap import dedent, indent

REPOSITORY = Path(__file__).resolve().parents[3]

SERVICE = "app/features/surveys/service.py"
ROUTES = "app/features/surveys/routes.py"
CONTAINER = "app/core/container.py"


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
        @post("/{{survey_id:int}}", opt={{"permission": PERMISSIONS.survey.view, "resource": "survey"}})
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
    container = root / "app/core/container.py"
    text = container.read_text()
    edits = (
        (
            "self.http = self.build_clients()",
            "self.http = self.build_clients()\n        self.surveys = SurveyService()",
        ),
        (
            'return {"key_cache": Provide(provide_key_cache, sync_to_thread=False)}',
            'return {"key_cache": Provide(provide_key_cache, sync_to_thread=False), "surveys": Provide(self.provide_surveys, sync_to_thread=False)}',
        ),
        (
            "    def build_clients(self)",
            "    def provide_surveys(self):\n        return self.surveys\n\n    def build_clients(self)",
        ),
    )
    for old, new in edits:
        # Fail loudly if the container changes shape, rather than silently
        # building a scenario that is never wired in.
        assert old in text, f"update shared_service: container lacks {old!r}"
        text = text.replace(old, new, 1)
    container.write_text(text + "\nfrom app.features.surveys.service import SurveyService\n")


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
    container = "app/core/container.py"
    replace(
        root,
        container,
        "            SQLAlchemyPlugin(config=[self.core_db, self.response_db]),\n",
        "            SQLAlchemyPlugin(config=[self.core_db, self.response_db]),\n            problem_details_plugin(),\n",
    )
    replace(
        root,
        container,
        '            # The exception handlers log failures themselves (see app/api/errors.py).\n            log_exceptions="never",\n',
        '            log_exceptions="always",\n            exception_logging_handler=log_exception,\n',
    )
    replace(
        root,
        container,
        "from app.core.settings import Settings\n",
        "from app.api.errors import log_exception, problem_details_plugin\nfrom app.core.settings import Settings\n",
    )


@cache
def frozen_repository() -> Path:
    """A copy of the repository's application and configuration with the
    frozen parts installed, built once per test run."""
    root = Path(tempfile.mkdtemp(prefix="flowcheck-frozen-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    shutil.copytree(REPOSITORY / "app", root / "app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(REPOSITORY / "pyproject.toml", root / "pyproject.toml")
    install_frozen(root)
    return root
