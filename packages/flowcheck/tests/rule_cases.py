"""Every rule's four configurations: one incorrect variant, plus corrected and
legitimately necessary variants that must not introduce the finding.

A variant is source appended to ``target`` or a function editing the copied
application. ``test_registry`` requires a case for every registered analysis
rule, so a new rule cannot land without one.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent

from support import (
    CONTAINER,
    ROUTES,
    SERVICE,
    append,
    path_route,
    replace,
    semantic_route,
    shared_service,
    validation_route,
)

Variant = str | Callable[[Path], None]


@dataclass(frozen=True)
class Case:
    rule: str
    target: str  # where the incorrect variant's finding must be reported
    bad: Variant
    clean: tuple[Variant, ...]
    providers: tuple[str, ...] = ()


def unchanged(root: Path) -> None:
    """The application as it is: the corrected configuration."""


# Semantic scenarios -----------------------------------------------------------


def retention(body):
    def apply(root):
        shared_service(
            root,
            "class SurveyService:\n    def __init__(self):\n        self.context = {}\n"
            "    async def submit(self, session):\n        stash(self.context, session)\n"
            "def stash(context, value):\n    alias = context\n    " + body + "\n",
        )
        semantic_route(
            root,
            "return await surveys.submit(core_session)",
            "surveys: NamedDependency[service.SurveyService], core_session: NamedDependency[AsyncSession]",
        )

    return apply


def cached_provider(provider, cached):
    def apply(root):
        append(
            root,
            SERVICE,
            "class RequestService:\n    def __init__(self, session):\n        self.session = session\n"
            "def provide_request_service(core_session):\n    return RequestService(core_session)\n",
        )
        replace(
            root,
            CONTAINER,
            'return {"key_cache": Provide(provide_key_cache, sync_to_thread=False)}',
            f'return {{"key_cache": Provide(provide_key_cache, sync_to_thread=False), "surveys": Provide({provider}, use_cache={cached}, sync_to_thread=False)}}',
            "\nfrom app.features.surveys.service import provide_request_service\n",
        )
        semantic_route(root, "return None", "surveys: NamedDependency[object]")

    return apply


def cache_in_constructor(root):
    replace(
        root,
        CONTAINER,
        "self.http = self.build_clients()",
        "self.http = self.build_clients()\n        self.cache = SharedKeyCache('probe', 64)",
        "\nfrom flowform_cache import SharedKeyCache\n",
    )


def grant_lookup(body):
    def apply(root):
        append(
            root,
            SERVICE,
            "from app.api.guards.permissions import repository\nasync def submit(grant, session):\n    " + body + "\n",
        )
        semantic_route(
            root,
            "return await service.submit(request.state.permission, core_session)",
            "request: Request, core_session: NamedDependency[AsyncSession]",
        )

    return apply


def unguarded(root):
    replace(root, ROUTES, "guards=[require_permission]", "guards=[]")


def unguarded_without_permission(root):
    unguarded(root)
    replace(
        root,
        ROUTES,
        'opt={"permission": PERMISSIONS.survey.view, "resource": "survey"},',
        "",
    )


def validation(body):
    return lambda root: validation_route(root, body)


def path_parameters(project, survey):
    return lambda root: path_route(root, project, survey)


# Graph scenarios ----------------------------------------------------------------


def modules(files: dict[str, str]):
    """Write new modules (relative path -> source) into the copied app."""

    def apply(root):
        for relative, source in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            init = path.parent / "__init__.py"
            if not init.exists():
                init.write_text("")
            path.write_text(dedent(source))

    return apply


def features(alpha_imports_beta: str, beta_imports_alpha: str):
    return modules(
        {
            "app/features/alpha/service.py": alpha_imports_beta,
            "app/features/beta/service.py": beta_imports_alpha,
        }
    )


def write_route(guarded: bool, body: str):
    """A mounted surveys route given a request session, with or without a guard."""

    def apply(root):
        (root / ROUTES).write_text(
            dedent(f"""
            from litestar import Router, post
            from litestar.di import NamedDependency
            from sqlalchemy import text
            from sqlalchemy.ext.asyncio import AsyncSession
            from app.api.guards.permissions.guard import require_permission
            @post("/{{survey_id:int}}")
            async def write_route(core_session: NamedDependency[AsyncSession]) -> None:
                {body}
            router = Router(
                path="/projects/{{project_id:int}}/surveys",
                route_handlers=[write_route],
                guards={"[require_permission]" if guarded else "[]"},
            )
        """)
        )

    return apply


# Hotspot scenarios -------------------------------------------------------------

LONG_DOCSTRING = '"""' + "\n            ".join(["Explains the probe."] * 50) + '"""'
DECIDER = """
        def probe(a, b, c, d, e, f):
            DOC
            if a:
                if b:
                    return 1
            if c and d:
                return 2
            if e:
                if f:
                    return 3
            elif b:
                return 4
            if a or c:
                return 5
            if d:
                return 6
            return 0
    """


def many_functions(count: int, *, decisions: bool, padding: int) -> str:
    body = "    if a:\n        if b:\n            return 1\n    return 0\n" if decisions else "    return a\n"
    functions = "".join(f"def probe_{index}(a, b):\n{body}\n" for index in range(count))
    notes = "".join(f"# Note {index}.\n" for index in range(padding))
    return '"""Probe module."""\n' + notes + functions


# The failure pipeline in app/api/errors.py, edited in place --------------------

ERRORS = "app/api/errors.py"
CLASSIFY = """    elif isinstance(error, ApplicationError):
        status = response_for(error)[0]
"""
SILENCE = "    if status < HTTP_500_INTERNAL_SERVER_ERROR:\n"


def edit_errors(old, new):
    def apply(root):
        replace(root, ERRORS, old, new)

    return apply


SCORING = """def {name}({a}, {b}):
            {c} = sum({a})
            {d} = len({b})
            if {c} > {d}:
                {c} = {d}
            ratio = round({c} / {d}, 2) if {d} else 0
            label = str(ratio)
            return label, ratio, {c}
"""
SCORING_REORDERED = """def tally(responses, scales):
            cap = len(scales)
            amount = sum(responses)
            if amount > cap:
                amount = cap
            share = round(amount / cap, 2) if cap else 0
            text = str(share)
            return text, share, amount
"""


def chained_route(count: int, *, decisions: bool):
    """A route running a chain of ``count`` service steps, each deciding
    (``if value and value.title``) or not."""

    def apply(root):
        steps = []
        for index in range(count):
            following = f"step{index + 1}(value)" if index + 1 < count else "value"
            if decisions:
                steps.append(f"def step{index}(value):\n    if value and value.title:\n        return {following}\n    return None\n")
            else:
                steps.append(f"def step{index}(value):\n    return {following}\n")
        append(root, SERVICE, "\n".join(steps))
        semantic_route(root, "return service.step0(data)")

    return apply


CONVERTER = """
        from litestar.plugins.problem_details import ProblemDetailsConfig, ProblemDetailsException
        class ProbeError(Exception):
            pass
        class ProbeMissingError(ProbeError):
            pass
        def convert(error):
            BODY
        PROBLEMS = ProblemDetailsConfig(exception_to_problem_detail_map={ProbeError: convert})
"""


CASES = [
    Case(
        "FF-R1-001",
        SERVICE,
        bad="""
        def probe(data):
            return process(data)
        def process(data):
            return execute(data)
        def execute(data):
            return str(data)
    """,
        clean=(
            """
        def probe(data):
            return str(data)
    """,
            """
        def probe(data):
            return process(data)
        def process(data):
            return execute(data.strip())
        def execute(data):
            return str(data)
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R2-001",
        SERVICE,
        bad="""
        import httpx
        async def probe():
            return httpx.AsyncClient()
    """,
        clean=(
            """
        import httpx
        async def probe(client: httpx.AsyncClient):
            return client
    """,
            """
        class RequestData:
            pass
        def probe():
            return RequestData()
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R2-002",
        SERVICE,
        bad="""
        from sqlalchemy.ext.asyncio import AsyncSession
        class ProbeService:
            def retain(self, session: AsyncSession):
                self.session = session
    """,
        clean=(
            """
        from sqlalchemy.ext.asyncio import AsyncSession
        class ProbeService:
            def use(self, session: AsyncSession):
                return session
    """,
            """
        class ProbeService:
            def retain(self, label: str):
                self.label = label
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R3-001",
        "app/capabilities/probe.py",
        bad="""
        from app.api.guards.permissions import tokens
        value = tokens.HEADER
    """,
        clean=(
            """
        from app.models.schema.types import DatabaseId
        value: DatabaseId = 1
    """,
            """
        from app.integrations.auth0.auth0 import create_auth0_client
        factory = create_auth0_client
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R3-002",
        SERVICE,
        bad="""
        from app.api.guards.permissions import tokens
        def probe(token, secret):
            return tokens.read(token, secret)
    """,
        clean=(
            """
        def probe(grant):
            return grant.user_id
    """,
            """
        from app.api.guards.permissions.tokens import Grant
        def probe(grant: Grant):
            return grant.permissions
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R3-003",
        "app/features/surveys/repository.py",
        bad="""
        async def probe(session: AsyncSession):
            await session.commit()
    """,
        clean=(
            """
        async def probe(session: AsyncSession):
            await session.flush()
    """,
            """
        class Message:
            def commit(self):
                return None
        def probe(message: Message):
            message.commit()
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        # Only the type server knows the alias is a session.
        "FF-R3-003",
        "app/features/surveys/repository.py",
        bad="""
        async def probe(session: AsyncSession):
            active = session
            await active.commit()
    """,
        clean=(
            """
        async def probe(session: AsyncSession):
            active = session
            await active.flush()
    """,
            """
        class Message:
            def commit(self):
                return None
        def probe():
            message = Message()
            message.commit()
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R3-004",
        SERVICE,
        bad="""
        from litestar.exceptions import HTTPException
        def probe():
            raise HTTPException(status_code=400)
    """,
        clean=(
            """
        from app.core.errors import AppError
        def probe():
            raise AppError()
    """,
            """
        class HTTPException(Exception):
            pass
        def probe():
            raise HTTPException()
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R4-001",
        SERVICE,
        bad="""
        from app.features.surveys import repository
        async def normalize_probe(session, survey_id):
            unused = await repository.get(session, survey_id)
            return str(survey_id).strip()
    """,
        clean=(
            """
        def normalize_probe(value):
            return value.strip()
    """,
            """
        from app.features.surveys import repository
        async def normalize_probe(session, survey_id):
            survey = await repository.get(session, survey_id)
            return survey.title.strip()
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R5-001",
        SERVICE,
        bad="""
        def probe(raw):
            data = SurveyRead.model_validate(raw)
            return SurveyRead.model_validate(data)
    """,
        clean=(
            """
        def probe(raw):
            return SurveyRead.model_validate(raw)
    """,
            """
        def probe(raw):
            data = SurveyRead.model_validate(raw)
            data.id = 2
            return SurveyRead.model_validate(data)
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R6-001",
        SERVICE,
        bad="""
        from app.features.surveys import repository
        async def probe(session, survey_id):
            first = await repository.get(session, survey_id)
            second = await repository.get(session, survey_id)
            return first, second
    """,
        clean=(
            """
        from app.features.surveys import repository
        async def probe(session, survey_id):
            first = await repository.get(session, survey_id)
            return first, first
    """,
            """
        from app.features.surveys import repository
        async def probe(session, survey_id):
            first = await repository.get(session, survey_id)
            await session.refresh(first)
            second = await repository.get(session, survey_id)
            return first, second
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "FF-R7-001",
        SERVICE,
        bad="""
        def probe(raw):
            data = SurveyRead.model_validate(raw)
            return SurveyRead(**data.model_dump())
    """,
        clean=(
            """
        def probe(raw):
            return SurveyRead.model_validate(raw)
    """,
            """
        def probe(raw):
            data = SurveyRead.model_validate(raw)
            return SurveyRead(**data.model_dump(exclude_none=True))
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "ruff/TRY203",
        SERVICE,
        bad="""
        def probe(value):
            try:
                return int(value)
            except Exception:
                raise
    """,
        clean=(
            """
        def probe(value):
            return int(value)
    """,
            """
        def probe(value):
            try:
                return int(value)
            except ValueError as exc:
                raise RuntimeError("invalid value") from exc
    """,
        ),
        providers=tuple(["ruff"]),
    ),
    Case(
        "FF-R9-001",
        SERVICE,
        bad="""
        from app.features.surveys import repository
        async def probe(session, survey_id):
            survey = await repository.get(session, survey_id)
            questions = await repository.get_questions(session, survey_id)
            settings = await repository.get_settings(session, survey_id)
            return survey, questions, settings
    """,
        clean=(
            """
        from app.features.surveys import repository
        async def probe(session, survey_id):
            return await repository.get(session, survey_id)
    """,
            """
        from app.features.surveys import repository
        async def probe(session, survey_id):
            survey = await repository.get(session, survey_id)
            questions = await repository.get_questions(session, survey.id)
            settings = await repository.get_settings(session, survey.id)
            return survey, questions, settings
    """,
        ),
        providers=tuple([]),
    ),
    Case(
        "pyright/reportUnnecessaryIsInstance",
        SERVICE,
        bad="""
        def probe(data: SurveyRead):
            if not isinstance(data.id, int):
                raise TypeError("invalid id")
            return data
    """,
        clean=(
            """
        def probe(data: SurveyRead):
            return data
    """,
            """
        def probe(value: object):
            if not isinstance(value, int):
                raise TypeError("invalid id")
            return value
    """,
        ),
        providers=tuple(["pyright"]),
    ),
    Case(
        "pyrefly/redundant-cast",
        SERVICE,
        bad="""
        from typing import cast
        def probe(data: SurveyRead) -> int:
            return cast(int, data.id)
    """,
        clean=(
            """
        def probe(data: SurveyRead) -> int:
            return data.id
    """,
            """
        from typing import cast
        def probe(value: object) -> int:
            return cast(int, value)
    """,
        ),
        providers=tuple(["pyrefly"]),
    ),
    Case(
        "FF-R2-003",
        SERVICE,
        bad=retention("alias['session'] = value"),
        clean=(
            retention("return value"),
            retention("alias['label'] = 'request processed'"),
        ),
    ),
    Case(
        "FF-R2-004",
        SERVICE,
        bad=cached_provider("provide_request_service", True),
        clean=(
            cached_provider("provide_request_service", False),
            cached_provider("provide_key_cache", True),
        ),
    ),
    Case(
        "FF-R2-005",
        CONTAINER,
        bad=cache_in_constructor,
        clean=(unchanged,),
    ),
    Case(
        "FF-R3-005",
        ROUTES,
        bad=validation("if not project_id or not survey_id:\n    raise ValueError('invalid input')\nreturn {}"),
        clean=(
            validation("return {}"),
            validation("if not project_id:\n    raise ValidationException('invalid input')\nreturn {}"),
        ),
    ),
    Case(
        "FF-R5-002",
        SERVICE,
        bad=grant_lookup("return await repository.get_grant(session, grant.sub, grant.project_id, grant.survey_id)"),
        clean=(
            grant_lookup("return grant"),
            grant_lookup("return await repository.get_grant(session, grant.sub, 999, grant.survey_id)"),
        ),
    ),
    Case(
        "FF-R5-004",
        ROUTES,
        bad=unguarded,
        clean=(unchanged, unguarded_without_permission),
    ),
    Case(
        "FF-R5-005",
        ROUTES,
        bad=path_parameters("int", "PathDatabaseId"),
        clean=(
            path_parameters("PathDatabaseId", "PathDatabaseId"),
            path_parameters("FromPath[int]", "Annotated[int, PathParameter(gt=0)]"),
        ),
    ),
    Case(
        "FF-R8-001",
        SERVICE,
        bad="""
        def leftover():
            return 1
    """,
        clean=(
            """
        def helper():
            return 1
        HELPERS = [helper]
    """,
            """
        class Box:
            def size(self):
                return 1
        SIZE = Box().size()
    """,
        ),
    ),
    Case(
        "FF-R3-006",
        "app/features/alpha/service.py",
        bad=features(
            "from app.features.beta import service as beta\n",
            "from app.features.alpha import service as alpha\n",
        ),
        clean=(
            features("from app.features.beta import service as beta\n", ""),
            features(
                "from app.features.beta import service as beta\n",
                "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from app.features.alpha import service as alpha\n",
            ),
        ),
    ),
    Case(
        # A cycle inside one feature, between modules.
        "FF-R3-006",
        "app/features/surveys/cycle_a.py",
        bad=modules(
            {
                "app/features/surveys/cycle_a.py": "from app.features.surveys import cycle_b\n",
                "app/features/surveys/cycle_b.py": "from app.features.surveys import cycle_a\n",
            }
        ),
        clean=(
            modules(
                {
                    "app/features/surveys/cycle_a.py": "from app.features.surveys import cycle_b\n",
                    "app/features/surveys/cycle_b.py": "VALUE = 1\n",
                }
            ),
        ),
    ),
    Case(
        "FF-R5-006",
        ROUTES,
        bad=write_route(False, "await core_session.commit()"),
        clean=(
            write_route(True, "await core_session.commit()"),
            write_route(False, 'await core_session.execute(text("SELECT 1"))'),
        ),
    ),
    Case(
        "FF-R8-002",
        SERVICE,
        bad="""
        def double(value: int) -> int:
            result = value * 2
            return result
        def probe():
            double(1)
    """,
        clean=(
            # The result is used.
            """
        def double(value: int) -> int:
            return value * 2
        def probe():
            return double(1)
    """,
            # Called for its effect: it changes its argument.
            """
        def record(items: list[int]) -> int:
            items.append(1)
            return len(items)
        def probe():
            record([])
    """,
            # Called for its effect: it raises on invalid input.
            """
        def checked(value: int) -> int:
            if value < 0:
                raise ValueError("negative")
            return value
        def probe():
            checked(1)
    """,
        ),
    ),
    Case(
        "FF-R3-007",
        "app/features/surveys/helpers.py",
        bad=modules({"app/features/surveys/helpers.py": "VALUE = 1\n"}),
        clean=(
            modules({"app/features/surveys/repository.py": "VALUE = 1\n"}),
            modules({"app/features/surveys/services/export.py": "VALUE = 1\n"}),
        ),
    ),
    Case(
        "FF-R3-008",
        "app/features/alpha/__init__.py",
        bad=modules({"app/features/alpha/service.py": "VALUE = 1\n"}),
        clean=(
            modules(
                {
                    "app/features/alpha/service.py": "VALUE = 1\n",
                    "app/features/alpha/routes.py": "VALUE = 1\n",
                }
            ),
        ),
    ),
    Case(
        "FF-R3-009",
        ROUTES,
        bad="""
        def format_title(value: str) -> str:
            return value.title()
    """,
        clean=(
            """
        from litestar import get as get_route
        @get_route("/recycled")
        async def recycled() -> int:
            def helper() -> int:
                return 1
            return helper()
    """,
        ),
    ),
    Case(
        "FF-R3-010",
        SERVICE,
        bad="""
        from app.features.health import routes as health_routes
    """,
        clean=(
            """
        from app.features.health import service as health_service
    """,
            """
        from typing import TYPE_CHECKING
        if TYPE_CHECKING:
            from app.features.health import routes as health_routes
    """,
        ),
    ),
    Case(
        # Declared: models never import integrations.
        "FF-R3-001",
        "app/models/probe.py",
        bad=modules({"app/models/probe.py": "from app.integrations import key_cache\n"}),
        clean=(modules({"app/models/probe.py": "from app.models.schema import types\n"}),),
    ),
    Case(
        "FF-R3-011",
        "app/features/health/service.py",
        bad="""
        from app.features.surveys.schemas import SurveyRead
    """,
        clean=(
            """
        from app.features.health.schemas import HealthStatus
    """,
            """
        from typing import TYPE_CHECKING
        if TYPE_CHECKING:
            from app.features.surveys.schemas import SurveyRead
    """,
        ),
    ),
    Case(
        "FF-R1-002",
        SERVICE,
        bad="""
        def default_limits():
            return {"surveys": 10, "questions": 50}
        def probe():
            return default_limits()["surveys"]
    """,
        clean=(
            # Two callers: a shared definition.
            """
        def default_limits():
            return {"surveys": 10, "questions": 50}
        def probe():
            return default_limits()["surveys"]
        def other():
            return default_limits()["questions"]
    """,
            # Passed as a value: a callback, not a layer.
            """
        def default_limits():
            return {"surveys": 10, "questions": 50}
        FACTORIES = [default_limits]
    """,
            # A block of configuration too large to inline comfortably.
            """
        def default_limits():
            return {
                "surveys": 10,
                "questions": 50,
                "responses": 10000,
                "exports": 5,
                "collaborators": 25,
                "webhooks": 3,
            }
        def probe():
            return default_limits()["surveys"]
    """,
            # Does work: a decision.
            """
        def limits(premium: bool):
            return {"surveys": 100} if premium else {"surveys": 10}
        def probe():
            return limits(True)["surveys"]
    """,
        ),
    ),
    Case(
        "FF-R4-002",
        SERVICE,
        bad="""
        import sys
        def probe():
            return sys.exc_info()
    """,
        clean=(
            # Received from the caller.
            """
        def probe(error: Exception):
            return error
    """,
            # Static interpreter facts are not hidden state.
            """
        import sys
        def probe():
            return sys.version
    """,
        ),
    ),
    Case(
        "FF-R6-002",
        SERVICE,
        bad="""
        import sys
        from litestar.logging.config import LoggingConfig
        from litestar.plugins.problem_details import ProblemDetailsConfig
        class ProbeError(Exception):
            pass
        def classify(error):
            return 404 if isinstance(error, ProbeError) else 500
        def convert(error):
            return classify(error)
        def hook(logger, scope, traceback):
            error = sys.exception()
            logger.warning("status %s", classify(error))
        LOGGING = LoggingConfig(exception_logging_handler=hook)
        PROBLEMS = ProblemDetailsConfig(exception_to_problem_detail_map={ProbeError: convert})
    """,
        clean=(
            # The logging hook records the failure without classifying it again.
            """
        import sys
        from litestar.logging.config import LoggingConfig
        from litestar.plugins.problem_details import ProblemDetailsConfig
        class ProbeError(Exception):
            pass
        def classify(error):
            return 404 if isinstance(error, ProbeError) else 500
        def convert(error):
            return classify(error)
        def hook(logger, scope, traceback):
            logger.warning("failed: %s", sys.exception())
        LOGGING = LoggingConfig(exception_logging_handler=hook)
        PROBLEMS = ProblemDetailsConfig(exception_to_problem_detail_map={ProbeError: convert})
    """,
            # Only one callback is registered for the failure.
            """
        from litestar.plugins.problem_details import ProblemDetailsConfig
        class ProbeError(Exception):
            pass
        def classify(error):
            return 404 if isinstance(error, ProbeError) else 500
        def convert(error):
            return classify(error)
        def describe(error):
            return classify(error)
        PROBLEMS = ProblemDetailsConfig(exception_to_problem_detail_map={ProbeError: convert})
    """,
        ),
    ),
    Case(
        "FF-R6-003",
        SERVICE,
        bad="""
        def area(width: int, height: int) -> int:
            return width * height
        def probe(width: int, height: int) -> int:
            first = area(width, height)
            second = area(width, height)
            return first + second
    """,
        clean=(
            # The inputs changed in between.
            """
        def area(width: int, height: int) -> int:
            return width * height
        def probe(width: int, height: int) -> int:
            first = area(width, height)
            width = width + 1
            second = area(width, height)
            return first + second
    """,
            # Only one of the calls runs.
            """
        def area(width: int, height: int) -> int:
            return width * height
        def probe(width: int, height: int, wide: bool) -> int:
            if wide:
                return area(width, height) * 2
            return area(width, height)
    """,
        ),
    ),
    Case(
        "FF-R8-003",
        SERVICE,
        bad="""
        from litestar.exceptions import HTTPException
        from litestar.plugins.problem_details import ProblemDetailsConfig
        class ProbeError(Exception):
            pass
        def convert(error):
            if isinstance(error, HTTPException):
                return 400
            return 500
        PROBLEMS = ProblemDetailsConfig(exception_to_problem_detail_map={ProbeError: convert})
    """,
        clean=(
            # A distinction the dispatch does not make.
            """
        from litestar.plugins.problem_details import ProblemDetailsConfig
        class ProbeError(Exception):
            pass
        def convert(error):
            if error.args:
                return 400
            return 500
        PROBLEMS = ProblemDetailsConfig(exception_to_problem_detail_map={ProbeError: convert})
    """,
            # Not a failure callback.
            """
        from litestar.exceptions import HTTPException
        def describe(error):
            if isinstance(error, HTTPException):
                return 400
            return 500
    """,
        ),
    ),
    Case(
        "FF-R8-004",
        SERVICE,
        bad="""
        def probe(items: list[int]) -> int:
            total = 0
            total = len(items)
            return total
    """,
        clean=(
            # Each value is read.
            """
        def probe(items: list[int]) -> int:
            total = 0
            for item in items:
                total += item
            return total
    """,
            # The default is read when the attempt fails.
            """
        def probe(items: list[int]) -> int | None:
            result = None
            try:
                result = len(items)
            except TypeError:
                pass
            return result
    """,
        ),
    ),
    Case(
        "FF-R8-005",
        SERVICE,
        bad="""
        def probe(value: int) -> int | None:
            if 1 > 2:
                return value
            return None
    """,
        clean=(
            """
        def probe(value: int) -> int | None:
            if value > 2:
                return value
            return None
    """,
            # An intentional loop forever is not a condition to remove.
            """
        def probe(value: int) -> int:
            while True:
                return value
    """,
        ),
    ),
    Case(
        "FF-C-001",
        SERVICE,
        bad="""
        import asyncio
        async def probe(sessions, lock):
            for session in sessions:
                try:
                    with lock:
                        async with asyncio.timeout(2):
                            await session.execute("SELECT 1")
                except OSError:
                    raise
    """,
        clean=(
            # Deep, but one mechanism.
            """
        def probe(a, b, c, d):
            if a:
                if b:
                    if c:
                        if d:
                            return 1
            return 0
    """,
            # Three mechanisms.
            """
        async def probe(sessions, lock):
            for session in sessions:
                try:
                    with lock:
                        await session.execute("SELECT 1")
                except OSError:
                    raise
    """,
        ),
    ),
    Case(
        "FF-C-002",
        SERVICE,
        bad=DECIDER.replace("DOC", LONG_DOCSTRING),
        clean=(
            # The same decisions in a short function: two categories, not three.
            DECIDER.replace("DOC", '"""Decide."""'),
            # Long but simple.
            f"""
        def probe(value):
            {LONG_DOCSTRING}
            return value
    """,
        ),
    ),
    Case(
        "FF-C-003",
        "app/features/surveys/hotspot_probe.py",
        bad=many_functions(16, decisions=True, padding=240),
        clean=(
            many_functions(16, decisions=False, padding=0),
            many_functions(4, decisions=True, padding=240),
        ),
    ),
    Case(
        "FF-C-004",
        SERVICE,
        # Long but simple: over in one measurement.
        bad=f"""
        def probe(value):
            {LONG_DOCSTRING}
            return value
    """,
        clean=(
            """
        def probe(value):
            \"\"\"Probe.\"\"\"
            return value
    """,
            # Over in many: reported once, as a hotspot (FF-C-002).
            DECIDER.replace("DOC", LONG_DOCSTRING),
        ),
    ),
    Case(
        "FF-C-005",
        "app/features/surveys/hotspot_probe.py",
        # Long but otherwise small: over in one measurement.
        bad=many_functions(4, decisions=False, padding=320),
        clean=(
            many_functions(4, decisions=False, padding=0),
            # Over in many: reported once, as a hotspot (FF-C-003).
            many_functions(16, decisions=True, padding=240),
        ),
    ),
    Case(
        "FF-R5-007",
        ERRORS,
        # The hook treats every application error as a 500; the response uses the table.
        bad=edit_errors(CLASSIFY, CLASSIFY.replace("response_for(error)[0]", "HTTP_500_INTERNAL_SERVER_ERROR")),
        clean=(
            unchanged,
            # The same statuses, written as a separate branch.
            edit_errors(
                CLASSIFY,
                "    elif isinstance(error, NotFoundError):\n        status = HTTP_404_NOT_FOUND\n" + CLASSIFY,
            ),
        ),
    ),
    Case(
        "FF-R5-008",
        ERRORS,
        # 500 and 503 responses are no longer logged.
        bad=edit_errors(SILENCE, SILENCE.replace("<", "<=").replace("HTTP_500_INTERNAL_SERVER_ERROR", "HTTP_503_SERVICE_UNAVAILABLE")),
        clean=(
            unchanged,
            # Expected outcomes recorded at debug level are not failures.
            edit_errors(
                "        return  # an expected outcome, not a failure\n",
                '        logger.debug("%s: %s", where, status)\n        return\n',
            ),
        ),
    ),
    Case(
        "FF-R8-006",
        ERRORS,
        # Litestar's HTTP exceptions never carry a status below 400.
        bad=edit_errors(
            "    if isinstance(error, HTTPException):\n",
            "    if isinstance(error, HTTPException) and error.status_code < 400:\n        return\n    if isinstance(error, HTTPException):\n",
        ),
        clean=(
            unchanged,
            # A status some HTTP exception can carry.
            edit_errors(
                "    if isinstance(error, HTTPException):\n",
                "    if isinstance(error, HTTPException) and error.status_code == 418:\n        return\n    if isinstance(error, HTTPException):\n",
            ),
        ),
    ),
    Case(
        "FF-R6-004",
        SERVICE,
        # The same scoring, renamed and with independent steps reordered.
        bad=f"""
        {SCORING.format(name="score", a="answers", b="weights", c="total", d="limit")}
        {SCORING_REORDERED}
    """,
        clean=(
            f"""
        {SCORING.format(name="score", a="answers", b="weights", c="total", d="limit")}
    """,
            # The same shape around different operations.
            f"""
        {SCORING.format(name="score", a="answers", b="weights", c="total", d="limit")}
        {SCORING.format(name="rank", a="answers", b="weights", c="total", d="limit").replace("sum(", "max(").replace("len(", "min(")}
    """,
        ),
    ),
    Case(
        "FF-R7-002",
        SERVICE,
        # A tuple built only to take its first item.
        bad="""
        def probe(values):
            first = (len(values), sum(values))[0]
            return first
    """,
        clean=(
            """
        def probe(values):
            return len(values)
    """,
            # Both items are used.
            """
        def probe(values):
            count, total = len(values), sum(values)
            return count, total
    """,
        ),
    ),
    Case(
        "FF-R8-007",
        SERVICE,
        # Litestar picked convert for ProbeError; convert picks again among subclasses.
        bad=CONVERTER.replace(
            "BODY",
            "if isinstance(error, ProbeMissingError):\n"
            "                return ProblemDetailsException(status_code=404)\n"
            "            return ProblemDetailsException(status_code=500)",
        ),
        clean=(
            CONVERTER.replace("BODY", "return ProblemDetailsException(status_code=500)"),
            # A class check that does not change the response.
            CONVERTER.replace(
                "BODY",
                "if isinstance(error, ProbeMissingError):\n"
                '                return ProblemDetailsException(status_code=500, title="Missing")\n'
                "            return ProblemDetailsException(status_code=500)",
            ),
        ),
    ),
    Case(
        "FF-C-006",
        ROUTES,
        # Nine functions, eight decisions, sixteen points of cognitive complexity.
        bad=chained_route(8, decisions=True),
        clean=(
            chained_route(2, decisions=True),
            # Long but undecided: over in functions only (FF-C-007).
            chained_route(8, decisions=False),
        ),
    ),
    Case(
        "FF-C-007",
        ROUTES,
        bad=chained_route(8, decisions=False),
        clean=(
            chained_route(2, decisions=False),
            # Over in many: reported once, as a hotspot (FF-C-006).
            chained_route(8, decisions=True),
        ),
    ),
    Case(
        "FF-C-008",
        SERVICE,
        bad="""
        def build(a, b, c):
            def later():
                return a + b + c
            return later
    """,
        clean=(
            # The dependencies are parameters, bound explicitly.
            """
        from functools import partial
        def later(a, b, c):
            return a + b + c
        def build(a, b, c):
            return partial(later, a, b, c)
    """,
            # A closure used in place never runs out of sight of its context.
            """
        def build(a, b, c):
            def later():
                return a + b + c
            return later()
    """,
        ),
    ),
    Case(
        "FF-C-009",
        SERVICE,
        bad="""
        class Probe:
            def __init__(self, policy):
                self.policy = policy
        def build():
            return Probe(policy=lambda scope: "a" if scope else "b")
    """,
        clean=(
            """
        class Probe:
            def __init__(self, policy):
                self.policy = policy
        def name_for(scope):
            return "a" if scope else "b"
        def build():
            return Probe(policy=name_for)
    """,
            # A lambda that only adapts a call decides nothing.
            """
        class Probe:
            def __init__(self, policy):
                self.policy = policy
        def build():
            return Probe(policy=lambda scope: str(scope))
    """,
        ),
    ),
    Case(
        "FF-C-010",
        SERVICE,
        bad="""
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        def build():
            provider = TracerProvider()
            trace.set_tracer_provider(provider)
            def later():
                return provider
            return later
    """,
        clean=(
            """
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        def build():
            provider = TracerProvider()
            trace.set_tracer_provider(provider)
            return provider
    """,
            # Deferred behaviour as its own function, bound explicitly.
            """
        from functools import partial
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        def later(provider):
            return provider
        def build():
            provider = TracerProvider()
            trace.set_tracer_provider(provider)
            return partial(later, provider)
    """,
        ),
    ),
    Case(
        "FF-R2-006",
        SERVICE,
        bad="""
        def run(first, second):
            try:
                return first.read()
            finally:
                first.close()
                second.close()
    """,
        clean=(
            """
        from contextlib import ExitStack
        def run(first, second):
            with ExitStack() as cleanup:
                cleanup.callback(second.close)
                cleanup.callback(first.close)
                return first.read()
    """,
            # One release has nothing after it to skip.
            """
        def run(first):
            try:
                return first.read()
            finally:
                first.close()
    """,
        ),
    ),
]
