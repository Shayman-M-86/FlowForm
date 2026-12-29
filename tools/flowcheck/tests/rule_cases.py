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
    KEY_CACHE_DEPENDENCY,
    ROUTES,
    SERVICE,
    append,
    feature_service,
    install_frozen,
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
    fixture: str = "module"
    inferred_types: bool = False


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
            KEY_CACHE_DEPENDENCY,
            KEY_CACHE_DEPENDENCY + f' "surveys": Provide({provider}, use_cache={cached}, sync_to_thread=False),',
            "\nfrom app.features.surveys.service import provide_request_service\n",
        )
        semantic_route(root, "return None", "surveys: NamedDependency[object]")

    return apply


def cache_in_constructor(root):
    replace(
        root,
        CONTAINER,
        "http = httpx.AsyncClient(timeout=5, follow_redirects=False)",
        "http = httpx.AsyncClient(timeout=5, follow_redirects=False)\n    cache = SharedKeyCache('probe', 64)",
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
        'opt={"permission": PERMISSIONS.survey.view},',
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
HOTSPOT_DECIDER = (
    DECIDER.replace("DOC", "configuration = {" + ", ".join(f"{index}: {index}" for index in range(90)) + "}")
    .replace("a, b, c, d, e, f", "a, b, c, d, e, f, " + ", ".join(f"input_{index}" for index in range(12)))
    .replace("return 0", "return " + " + ".join(f"input_{index}" for index in range(12)))
)


def many_functions(count: int, *, decisions: bool, padding: int) -> str:
    body = "    if a:\n        if b:\n            return 1\n    return 0\n" if decisions else "    return a\n"
    functions = "".join(f"def probe_{index}(a, b):\n{body}\n" for index in range(count))
    notes = "".join(f'setting_{index} = {{"value": {index}}}\n' for index in range(padding))
    return '"""Probe module."""\n' + notes + functions


# The failure pipeline in app/api/errors.py, edited in place --------------------

ERRORS = "app/api/errors.py"
CLASSIFY = """    elif isinstance(error, ApplicationError):
        status = response_for(error)[0]
"""
SILENCE = "    if status < HTTP_500_INTERNAL_SERVER_ERROR:\n"


def edit_errors(old, new):
    """An edit to the frozen failure pipeline (fixtures/frozen/errors.py),
    installed in the copy first."""

    def apply(root):
        install_frozen(root)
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


def chained_route(count: int, *, decisions: bool, exposed: bool = False, spread: bool = False):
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
        if exposed:
            # Independent consumers bypass the outer operation, so these
            # steps are interfaces rather than its private implementation.
            calls = ", ".join(f"step{index}(value)" for index in range(count))
            append(root, SERVICE, f"def other_consumer(value):\n    return ({calls})\n")
        if spread:
            # Domains provide an independent signal beyond control flow and
            # navigation; cognitive complexity and paths count together.
            for name in ("first", "second"):
                directory = root / f"app/features/{name}"
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "__init__.py").touch()
                (directory / "service.py").write_text(f"def {name}(value):\n    return value\n")
            append(
                root,
                SERVICE,
                "from app.features.first.service import first\nfrom app.features.second.service import second\n"
                "def operation(value):\n    first(value)\n    second(value)\n    return step0(value)\n",
            )
        semantic_route(root, "return service.operation(data)" if spread else "return service.step0(data)")

    return apply


def fanned_route(count: int):
    """One implementation entry with independent leaf helpers."""

    def apply(root):
        helpers = "\n".join(f"def leaf{index}(value):\n    return value\n" for index in range(count))
        calls = ", ".join(f"leaf{index}(value)" for index in range(count))
        append(root, SERVICE, helpers + f"\ndef operation(value):\n    return ({calls})[-1]\n")
        semantic_route(root, "return service.operation(data)")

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


def big_class(*, methods: int, coupled: int, padding: int) -> str:
    """A class with ``methods`` methods, referring to ``coupled`` classes,
    containing ``padding`` annotated fields."""
    others = "".join(f"class Part{index}:\n    pass\n" for index in range(coupled))
    body = "".join(f"    def step{index}(self):\n        return Part{index % max(coupled, 1)}() if {coupled} else None\n" for index in range(methods))
    notes = "".join(f"    field_{index}: str | None = None\n" for index in range(padding))
    return f"{others}class Probe:\n{notes}{body}"


def classified(root):
    (root / "app/core/probe.py").write_text('"""Core probe."""\n')


def unclassified(root):
    (root / "app/scratch").mkdir(exist_ok=True)
    (root / "app/scratch/__init__.py").write_text("")


def with_future(feature: str):
    def apply(root):
        path = root / SERVICE
        path.write_text(f"from __future__ import {feature}\n" + path.read_text())

    return apply


HEALTH = "app/features/health/routes.py"
SCHEMAS = "app/features/surveys/schemas.py"
GUARD_MODULE = "app/api/guards/permissions/guard.py"


def edit(path, old, new):
    def apply(root):
        replace(root, path, old, new)

    return apply


def summary_route(root):
    """A second survey endpoint, mounted but not declared in system.toml."""
    replace(
        root,
        ROUTES,
        "router = Router(",
        '@get("/{survey_id:int}/summary", opt={"permission": PERMISSIONS.survey.view})\n'
        "async def survey_summary(project_id: PathProjectId, survey_id: PathSurveyId) -> SurveyRead:\n"
        "    return await service.get_survey(project_id, survey_id)\n\n\nrouter = Router(",
    )
    replace(root, ROUTES, "route_handlers=[get_survey]", "route_handlers=[get_survey, survey_summary]")


def renamed(path_old_new):
    def apply(root):
        for path, old, new in path_old_new:
            file = root / path
            file.write_text(file.read_text().replace(old, new))

    return apply


RESPONSE_MODEL = """
        from sqlalchemy import BigInteger
        from sqlalchemy.orm import Mapped, mapped_column
        from app.models.orm.base import BASE
        from app.models.schema.types import IDENTITY
        class ProbeRow(BASE):
            __tablename__ = "probe_rows"
            id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
            subject_id: Mapped[IDENTITY] = mapped_column(BigInteger)
"""


def transaction_route(*, service_begins: bool, route_begins: bool):
    """A route writing through a service function, with the transaction opened
    in the service, in the route, or nowhere."""
    write = "session.add(object())"
    body = f"async with session.begin():\n        {write}" if service_begins else write

    def apply(root):
        append(root, SERVICE, f"from sqlalchemy.ext.asyncio import AsyncSession\nasync def save_probe(session: AsyncSession) -> None:\n    {body}\n")
        call = "await service.save_probe(core_session)"
        semantic_route(
            root,
            f"async with core_session.begin():\n                {call}" if route_begins else call,
            "core_session: NamedDependency[AsyncSession]",
        )

    return apply


def read_through_service(root):
    """A route reading through its feature's service, which uses the repository."""
    append(
        root,
        SERVICE,
        "async def get_through_service(session):\n    from app.features.surveys import repository\n    return await repository.get(session, 1)\n",
    )
    semantic_route(root, "return await service.get_through_service(core_session)", "core_session: NamedDependency[AsyncSession]")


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
        fixture="application",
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
        fixture="application",
    ),
    Case(
        "FF-R3-002",
        SERVICE,
        bad="""
        from app.api.guards.permissions import tokens
        def probe(token, profile: tokens.PermissionTokens):
            return tokens.PermissionTokens.read(profile, token)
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
        inferred_types=True,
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
        from app.models.schema.types import SurveyId
        def probe(data: SurveyRead) -> SurveyId:
            return cast(SurveyId, data.id)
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
        fixture="application",
    ),
    Case(
        "FF-R2-004",
        SERVICE,
        bad=cached_provider("provide_request_service", True),
        clean=(
            cached_provider("provide_request_service", False),
            cached_provider("provide_key_cache", True),
        ),
        fixture="application",
    ),
    Case(
        "FF-R2-005",
        CONTAINER,
        bad=cache_in_constructor,
        clean=(unchanged,),
        fixture="application",
    ),
    Case(
        "FF-R3-005",
        ROUTES,
        bad=validation("if not project_id or not survey_id:\n    raise ValueError('invalid input')\nreturn {}"),
        clean=(
            validation("return {}"),
            validation("if not project_id:\n    raise ValidationException('invalid input')\nreturn {}"),
        ),
        fixture="routes",
    ),
    Case(
        "FF-R5-002",
        SERVICE,
        bad=grant_lookup("return await repository.get_grant(session, grant.user_id, grant.project_id, grant.survey_id)"),
        clean=(
            grant_lookup("return grant"),
            grant_lookup("return await repository.get_grant(session, grant.user_id, 999, grant.survey_id)"),
        ),
        fixture="application",
    ),
    Case(
        "FF-R5-004",
        ROUTES,
        bad=unguarded,
        clean=(unchanged, unguarded_without_permission),
        fixture="application",
    ),
    Case(
        "FF-R5-005",
        ROUTES,
        bad=path_parameters("int", "PathSurveyId"),
        clean=(
            path_parameters("PathProjectId", "PathSurveyId"),
            path_parameters("FromPath[int]", "Annotated[int, PathParameter(gt=0)]"),
        ),
        fixture="routes",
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
        fixture="application",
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
        fixture="application",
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
        fixture="application",
    ),
    Case(
        "FF-R5-006",
        ROUTES,
        bad=write_route(False, "await core_session.commit()"),
        clean=(
            write_route(True, "await core_session.commit()"),
            write_route(False, 'await core_session.execute(text("SELECT 1"))'),
        ),
        fixture="application",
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
        fixture="application",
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
        fixture="application",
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
        fixture="application",
    ),
    Case(
        # Declared: models never import integrations.
        "FF-R3-001",
        "app/models/probe.py",
        bad=modules({"app/models/probe.py": "from app.integrations import key_cache\n"}),
        clean=(modules({"app/models/probe.py": "from app.models.schema import types\n"}),),
        fixture="application",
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
        fixture="application",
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
            # A complete policy with several cases encapsulates enough work.
            """
        def limits(premium: bool, enterprise: bool):
            if enterprise:
                return {"surveys": 1000, "questions": 10000}
            if premium:
                return {"surveys": 100, "questions": 500}
            return {"surveys": 10, "questions": 50}
        def probe():
            return limits(True, False)["surveys"]
    """,
        ),
    ),
    Case(
        "FF-R3-018",
        SERVICE,
        # A service class that is not a FeatureService: routes cannot receive it.
        bad="""
        class SurveyService:
            def __init__(self, cipher):
                self.cipher = cipher
    """,
        clean=(
            unchanged,
            # Subclassed, keyed, constructed into a variable of that name, registered.
            feature_service,
        ),
        fixture="application",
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
            # The last value of a pass is read by the while test that runs next.
            """
        def probe(items: list[int]) -> int:
            total = 0
            after = 0
            while batch := [item for item in items if item > after][:2]:
                total += len(batch)
                after = batch[-1]
            return total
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
        bad=HOTSPOT_DECIDER,
        clean=(
            # Branching and condition count are one signal, not two votes.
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
        bad=many_functions(24, decisions=True, padding=240),
        clean=(
            many_functions(16, decisions=False, padding=0),
            many_functions(4, decisions=True, padding=240),
        ),
    ),
    Case(
        "FF-C-004",
        SERVICE,
        # Substantial length excess, even without independent signals.
        bad="def probe(value):\n" + "    value += 1\n" * 160 + "    return value\n",
        clean=(
            """
        def probe(value):
            \"\"\"Probe.\"\"\"
            return value
    """,
            # Over in many: reported once, as a hotspot (FF-C-002).
            HOTSPOT_DECIDER,
        ),
    ),
    Case(
        "FF-C-005",
        "app/features/surveys/hotspot_probe.py",
        # Long but otherwise small: substantially over in one measurement.
        bad=many_functions(4, decisions=False, padding=480),
        clean=(
            many_functions(4, decisions=False, padding=0),
            # Over in many: reported once, as a hotspot (FF-C-003).
            many_functions(24, decisions=True, padding=240),
        ),
    ),
    Case(
        "FF-R5-007",
        ERRORS,
        # The hook treats every application error as a 500; the response uses the table.
        bad=edit_errors(CLASSIFY, CLASSIFY.replace("response_for(error)[0]", "HTTP_500_INTERNAL_SERVER_ERROR")),
        clean=(
            install_frozen,
            # The same statuses, written as a separate branch.
            edit_errors(
                CLASSIFY,
                "    elif isinstance(error, NotFoundError):\n        status = HTTP_404_NOT_FOUND\n" + CLASSIFY,
            ),
        ),
        fixture="failure",
    ),
    Case(
        "FF-R5-008",
        ERRORS,
        # 500 and 503 responses are no longer logged.
        bad=edit_errors(SILENCE, SILENCE.replace("<", "<=").replace("HTTP_500_INTERNAL_SERVER_ERROR", "HTTP_503_SERVICE_UNAVAILABLE")),
        clean=(
            install_frozen,
            # Expected outcomes recorded at debug level are not failures.
            edit_errors(
                "        return  # an expected outcome, not a failure\n",
                '        logger.debug("%s: %s", where, status)\n        return\n',
            ),
        ),
        fixture="failure",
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
            install_frozen,
            # A status some HTTP exception can carry.
            edit_errors(
                "    if isinstance(error, HTTPException):\n",
                "    if isinstance(error, HTTPException) and error.status_code == 418:\n        return\n    if isinstance(error, HTTPException):\n",
            ),
        ),
        fixture="failure",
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
        # Independent control-flow, navigation and cross-domain signals.
        bad=chained_route(10, decisions=True, exposed=True, spread=True),
        clean=(
            chained_route(2, decisions=True),
            # Deep but not branching much: over in indirection only (FF-C-007).
            chained_route(5, decisions=True, exposed=True),
        ),
        fixture="routes",
    ),
    Case(
        "FF-C-007",
        ROUTES,
        # Six deciding steps: working indirection reaches 1.5x its limit.
        bad=chained_route(6, decisions=True, exposed=True),
        clean=(
            # A modest amount of local delegation remains acceptable.
            fanned_route(2),
            # Over in many: reported once, as a hotspot (FF-C-006).
            chained_route(10, decisions=True, exposed=True, spread=True),
        ),
        fixture="routes",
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
    Case(
        "FF-C-011",
        SERVICE,
        bad=big_class(methods=21, coupled=21, padding=300),
        clean=(
            big_class(methods=3, coupled=2, padding=0),
            # A modest methods excess is advisory.
            big_class(methods=21, coupled=2, padding=0),
        ),
    ),
    Case(
        "FF-C-012",
        SERVICE,
        bad=big_class(methods=30, coupled=2, padding=0),
        clean=(
            big_class(methods=3, coupled=2, padding=0),
            big_class(methods=21, coupled=2, padding=0),
            # Over in many: reported once, as a hotspot (FF-C-011).
            big_class(methods=21, coupled=21, padding=300),
        ),
    ),
    Case(
        "FF-R3-012",
        "app/scratch/__init__.py",
        bad=unclassified,
        clean=(
            unchanged,
            # A new file where the architecture declares a role.
            classified,
        ),
        fixture="application",
    ),
    Case(
        "FF-R2-007",
        SERVICE,
        # If the request raises, the client is never closed.
        bad="""
        import httpx
        async def probe(url):
            client = httpx.AsyncClient()
            response = await client.get(url)
            await client.aclose()
            return response
    """,
        clean=(
            """
        import httpx
        async def probe(url):
            async with httpx.AsyncClient() as client:
                return await client.get(url)
    """,
            # Released in finally: every path passes it.
            """
        import httpx
        async def probe(url):
            client = httpx.AsyncClient()
            try:
                return await client.get(url)
            finally:
                await client.aclose()
    """,
        ),
    ),
    Case(
        "FF-R6-005",
        SERVICE,
        # The second test can only see a value the first already ruled out.
        bad="""
        def probe(survey):
            if survey is None:
                raise LookupError("missing")
            title = survey.title
            if survey is None:
                return ""
            return title
    """,
        clean=(
            """
        def probe(survey):
            if survey is None:
                raise LookupError("missing")
            return survey.title
    """,
            # Reassigned in between: the second test is about a new value.
            """
        def probe(survey, fallback):
            if survey is None:
                survey = fallback
            if survey is None:
                return ""
            return survey.title
    """,
        ),
    ),
    Case(
        "FF-M-001",
        SERVICE,
        bad=with_future("annotations"),
        clean=(unchanged, with_future("generator_stop")),
        fixture="application",
    ),
    Case(
        "FF-M-101",
        SERVICE,
        bad="""
        def probe(kind):
            if kind == "created":
                return 1
            elif kind == "updated":
                return 2
            elif kind == "deleted":
                return 3
            return 0
    """,
        clean=(
            """
        def probe(kind):
            match kind:
                case "created":
                    return 1
                case "updated":
                    return 2
                case "deleted":
                    return 3
            return 0
    """,
            # Different subjects: not one match.
            """
        def probe(kind, state, flag):
            if kind == "created":
                return 1
            elif state == "open":
                return 2
            elif flag:
                return 3
            return 0
    """,
        ),
    ),
    Case(
        "FF-M-102",
        SERVICE,
        bad="""
        from dataclasses import dataclass
        @dataclass
        class Probe:
            title: str
    """,
        clean=(
            """
        from dataclasses import dataclass
        @dataclass(slots=True, frozen=True)
        class Probe:
            title: str
    """,
            # Not a dataclass.
            """
        class Probe:
            title: str
    """,
        ),
    ),
    Case(
        "FF-M-103",
        SERVICE,
        bad="""
        import asyncio
        async def probe(first, second):
            return await asyncio.gather(first(), second())
    """,
        clean=(
            """
        import asyncio
        async def probe(first, second):
            async with asyncio.TaskGroup() as group:
                one, two = group.create_task(first()), group.create_task(second())
            return one.result(), two.result()
    """,
            """
        import asyncio
        async def probe():
            await asyncio.sleep(0)
    """,
        ),
    ),
    Case(
        "FF-M-104",
        SERVICE,
        bad="""
        def probe(items, size):
            for start in range(0, len(items), size):
                yield items[start : start + size]
    """,
        clean=(
            """
        from itertools import batched
        def probe(items, size):
            yield from batched(items, size)
    """,
            # Stepping through indexes without slicing.
            """
        def probe(items, size):
            for start in range(0, len(items), size):
                yield items[start]
    """,
        ),
    ),
    Case(
        "FF-M-105",
        SERVICE,
        bad="""
        class Probe:
            def copy(self) -> Probe:
                return Probe()
    """,
        clean=(
            """
        from typing import Self
        class Probe:
            def copy(self) -> Self:
                return type(self)()
    """,
            # A staticmethod has no Self.
            """
        class Probe:
            @staticmethod
            def make() -> Probe:
                return Probe()
    """,
        ),
    ),
    Case(
        "FF-R3-013",
        ROUTES,
        bad=summary_route,
        clean=(unchanged, edit(SERVICE, "async def get_survey(", "def probe_helper():\n    return None\n\n\nasync def get_survey(")),
        fixture="routes",
    ),
    Case(
        "FF-R3-014",
        HEALTH,
        # The contract declares the database ping; the handler stops doing it.
        bad=edit(HEALTH, "    await check_databases(core_session, response_session)\n", ""),
        clean=(unchanged, edit(HEALTH, '"""Check connectivity to both databases."""', '"""Check that both databases answer."""')),
        fixture="application",
    ),
    Case(
        "FF-R3-015",
        SERVICE,
        bad=edit(SERVICE, "SurveyRead(id=survey_id, project_id=project_id)", "SurveyRead(id=project_id, project_id=survey_id)"),
        clean=(
            unchanged,
            edit(SERVICE, "SurveyRead(id=survey_id, project_id=project_id)", "SurveyRead(id=SurveyId(int(survey_id)), project_id=project_id)"),
        ),
        fixture="application",
    ),
    Case(
        "FF-R3-016",
        SERVICE,
        # A person's id in the response database.
        bad=RESPONSE_MODEL.replace("BASE", "ResponseBase").replace("IDENTITY", "UserId"),
        clean=(
            RESPONSE_MODEL.replace("BASE", "ResponseBase").replace("IDENTITY", "SurveyId"),
            RESPONSE_MODEL.replace("BASE", "CoreBase").replace("IDENTITY", "UserId"),
        ),
    ),
    Case(
        "FF-R5-009",
        ROUTES,
        # Nothing authorizes the request any more.
        bad=edit(ROUTES, "    guards=[require_permission],\n", ""),
        clean=(unchanged, edit(ROUTES, 'tags=["Surveys"]', 'tags=["Surveys", "Projects"]')),
        fixture="application",
    ),
    Case(
        "FF-R5-010",
        SCHEMAS,
        bad=renamed([(SCHEMAS, "    project_id: Annotated[ProjectId, Gt(0)]", '    project_id: Annotated[ProjectId, Gt(0)]\n    token: str = ""')]),
        clean=(
            unchanged,
            renamed([(SCHEMAS, "    project_id: Annotated[ProjectId, Gt(0)]", '    project_id: Annotated[ProjectId, Gt(0)]\n    title: str = ""')]),
        ),
        fixture="application",
    ),
    Case(
        "FF-R5-011",
        ROUTES,
        # The declared establisher of `authorized` no longer exists.
        bad=renamed([(GUARD_MODULE, "def require_permission(", "def require_access("), (ROUTES, "require_permission", "require_access")]),
        clean=(unchanged, renamed([(SERVICE, "def get_survey(", "def fetch_survey("), (ROUTES, "service.get_survey(", "service.fetch_survey(")])),
        fixture="application",
    ),
    Case(
        "FF-R2-008",
        SERVICE,
        # The route's write is never committed: nothing opens a transaction.
        bad=transaction_route(service_begins=False, route_begins=False),
        clean=(
            transaction_route(service_begins=True, route_begins=False),
            # The transaction opened by the caller covers the service's write.
            transaction_route(service_begins=False, route_begins=True),
        ),
        fixture="application",
    ),
    Case(
        "FF-R3-017",
        ROUTES,
        # The handler reads through the repository itself, bypassing the service.
        bad=lambda root: semantic_route(
            root,
            "return await repository.get(core_session, 1)",
            "core_session: NamedDependency[AsyncSession]",
            extra="from app.features.surveys import repository",
        ),
        clean=(
            unchanged,
            # The same read, through the feature's service.
            read_through_service,
        ),
        fixture="routes",
    ),
    Case(
        "FF-N-001",
        SERVICE,
        # Data before the resource id.
        bad="""
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.features.surveys.schemas import SurveyRead
        from app.models.schema.types import ProjectId
        async def probe(session: AsyncSession, data: SurveyRead, project_id: ProjectId) -> None:
            return None
    """,
        clean=(
            """
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.features.surveys.schemas import SurveyRead
        from app.models.schema.types import ProjectId
        async def probe(session: AsyncSession, project_id: ProjectId, data: SurveyRead) -> None:
            return None
    """,
            # The actor before the resources it acts on.
            """
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.models.schema.types import ProjectId, UserId
        async def probe(session: AsyncSession, user_id: UserId, project_id: ProjectId) -> None:
            return None
    """,
        ),
    ),
    Case(
        "FF-N-002",
        "app/features/surveys/repository.py",
        # The statement is built on every call.
        bad="""
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.models.orm import Survey
        async def probe(session: AsyncSession, survey_id: int):
            return await session.scalar(select(Survey).where(Survey.id == survey_id))
    """,
        clean=(
            # Built once, above the function; the value is an execution parameter.
            """
        from sqlalchemy import bindparam, select
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.models.orm import Survey
        _PROBE = select(Survey).where(Survey.id == bindparam("survey_id"))
        async def probe(session: AsyncSession, survey_id: int):
            return await session.scalar(_PROBE, {"survey_id": survey_id})
    """,
            # A few known shapes, each built at import by a helper, chosen per call.
            """
        from sqlalchemy import bindparam, select
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.models.orm import Survey
        def probe_statement(locked: bool):
            statement = select(Survey).where(Survey.id == bindparam("survey_id"))
            return statement.with_for_update() if locked else statement
        _PROBE = {locked: probe_statement(locked) for locked in (False, True)}
        async def probe(session: AsyncSession, survey_id: int, locked: bool):
            return await session.scalar(_PROBE[locked], {"survey_id": survey_id})
    """,
            # Methods that share a statement method's name on other objects.
            """
        async def probe(columns: dict[str, str], names: list[str]) -> str:
            return ", ".join(names) + str(list(columns.values()))
    """,
        ),
    ),
    Case(
        "FF-N-002",
        "app/features/surveys/repository.py",
        # A helper the coroutine calls builds the statement per call.
        bad="""
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.models.orm import Survey
        def scoped(survey_id: int):
            return select(Survey).where(Survey.id == survey_id)
        async def probe(session: AsyncSession, survey_id: int):
            return await session.scalar(scoped(survey_id))
    """,
        clean=(
            """
        from sqlalchemy import bindparam, select
        from sqlalchemy.ext.asyncio import AsyncSession
        from app.models.orm import Survey
        def scoped():
            return select(Survey).where(Survey.id == bindparam("survey_id"))
        _PROBE = scoped()
        async def probe(session: AsyncSession, survey_id: int):
            return await session.scalar(_PROBE, {"survey_id": survey_id})
    """,
        ),
    ),
]
