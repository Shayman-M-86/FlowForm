"""Shared semantic facts against FlowForm's real wiring and controlled changes."""

from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from flowcheck.cli import main, report  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.rules import analyse  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402

SERVICE = "app/features/surveys/service.py"
ROUTES = "app/features/surveys/routes.py"


def append(root, path, source):
    file = root / path
    file.write_text(file.read_text() + "\n" + dedent(source))


def route(root, body, parameters="data: SurveyRead", extra=""):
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


def findings(root, rule):
    return [finding for finding in analyse(Project(root)) if finding.rule == rule]


def test_real_execution_contexts_and_exact_call_targets(app_copy):
    graph = Project(app_copy).execution()
    phases = {(entry.symbol, entry.phase) for entry in graph.entries}
    assert ("app.core.app.create_app", "startup") in phases
    assert ("app.integrations.key_cache.key_cache_lifespan", "lifespan") in phases
    survey = next(
        entry
        for entry in graph.entries
        if entry.symbol == "app.features.surveys.routes.get_survey"
    )
    assert survey.guarantees == ("authenticated identity", "resource authorization")
    health = next(
        entry
        for entry in graph.entries
        if entry.symbol == "app.features.health.routes.readiness"
    )
    assert health.guarantees == ()
    calls = [
        edge
        for edge in graph.edges
        if edge.source.path == ROUTES and edge.kind == "await"
    ]
    assert [edge.target for edge in calls] == [
        "app.features.surveys.service.get_survey"
    ]
    sessions = [
        edge
        for edge in graph.edges
        if edge.target == "app.features.health.service.check_databases"
    ]
    assert sessions and all(
        fact.lifetimes == ("request",) for _, fact in sessions[0].arguments
    )
    origins = [fact.proof for _, fact in sessions[0].arguments]
    assert any("database=core" in text for text in origins[0])
    assert any("database=response" in text for text in origins[1])


@pytest.mark.parametrize("async_helper", [False, True])
def test_validated_body_propagates_through_alias_return_and_module(
    app_copy, async_helper
):
    helper = app_copy / "app/capabilities/semantic_helper.py"
    helper.write_text(
        ("async " if async_helper else "")
        + "def relay(value):\n    alias = value\n    return alias\n"
    )
    append(
        app_copy,
        SERVICE,
        f"""
        from app.capabilities.semantic_helper import relay
        async def submit(data):
            value = {"await " if async_helper else ""}relay(data)
            return SurveyRead.model_validate(value)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    found = findings(app_copy, "FF-R5-001")
    assert len(found) == 1
    assert found[0].path == SERVICE and found[0].evidence
    assert any("Litestar validates request body" in line for line in found[0].evidence)


@pytest.mark.parametrize(
    "effect",
    [
        "alias = data\n    alias.id = None",
        "unknown(data)",
        "if flag:\n        data = SurveyRead.model_construct(id=1, project_id=2)",
        "try:\n        data = SurveyRead.model_validate(raw)\n    except ValueError:\n        data = raw",
    ],
)
def test_mutation_unknown_calls_and_raw_paths_withhold_guarantee(app_copy, effect):
    append(app_copy, SERVICE, "def raw_source():\n    return unknown()\n")
    append(
        app_copy,
        SERVICE,
        "async def submit(data, flag, raw):\n    "
        + effect
        + "\n    return SurveyRead.model_validate(data)\n",
    )
    route(
        app_copy,
        "return await service.submit(data, flag, service.raw_source())",
        "data: SurveyRead, flag: bool",
    )
    assert not findings(app_copy, "FF-R5-001")


def test_both_validated_branches_keep_guarantee(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        async def submit(data, flag):
            if flag:
                alias = data
            else:
                alias = data
            return SurveyRead.model_validate(alias)
    """,
    )
    route(
        app_copy,
        "return await service.submit(data, flag)",
        "data: SurveyRead, flag: bool",
    )
    assert len(findings(app_copy, "FF-R5-001")) == 1


def test_same_service_called_by_raw_route_does_not_assume_global_guarantee(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        async def submit(data):
            return SurveyRead.model_validate(data)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    append(
        app_copy,
        ROUTES,
        """
        @post("/raw", opt={"permission": PERMISSIONS.survey.view, "resource": "survey"})
        async def raw_route(data: dict):
            return await service.submit(data)
        routes.append(raw_route)
    """,
    )
    assert not findings(app_copy, "FF-R5-001")


def shared_service(root, source):
    append(root, SERVICE, source)
    container = root / "app/core/container.py"
    text = container.read_text()
    text = text.replace(
        "self.http = self.build_clients()",
        "self.http = self.build_clients()\n        self.surveys = SurveyService()",
    )
    text = text.replace(
        'return {"key_cache": Provide(provide_key_cache, sync_to_thread=False)}',
        'return {"key_cache": Provide(provide_key_cache, sync_to_thread=False), "surveys": Provide(self.provide_surveys, sync_to_thread=False)}',
    )
    text = text.replace(
        "    def build_services(self):",
        "    def provide_surveys(self):\n        return self.surveys\n\n    def build_services(self):",
    )
    container.write_text(
        text + "\nfrom app.features.surveys.service import SurveyService\n"
    )


def test_unannotated_session_escapes_through_helper_and_container_alias(app_copy):
    shared_service(
        app_copy,
        """
        class SurveyService:
            def __init__(self):
                self.context = {}
            async def submit(self, session):
                save_context(self.context, session)
        def save_context(context, value):
            alias = context
            alias["session"] = value
    """,
    )
    route(
        app_copy,
        "return await surveys.submit(core_session)",
        "surveys: NamedDependency[service.SurveyService], core_session: NamedDependency[AsyncSession]",
    )
    found = findings(app_copy, "FF-R2-003")
    assert found and found[0].path == SERVICE
    assert any("save_context" in text for text in found[0].evidence)


def test_shared_service_consumes_session_without_retaining_it(app_copy):
    shared_service(
        app_copy,
        """
        class SurveyService:
            async def submit(self, session):
                return await session.execute("SELECT 1")
    """,
    )
    route(
        app_copy,
        "return await surveys.submit(core_session)",
        "surveys: NamedDependency[service.SurveyService], core_session: NamedDependency[AsyncSession]",
    )
    assert not findings(app_copy, "FF-R2-003")


@pytest.mark.parametrize("cached", [True, False])
def test_nested_provider_caching_does_not_confuse_visibility_and_lifetime(
    app_copy, cached
):
    append(
        app_copy,
        SERVICE,
        """
        class RequestService:
            def __init__(self, session):
                self.session = session
        def provide_request_service(core_session):
            return RequestService(core_session)
    """,
    )
    container = app_copy / "app/core/container.py"
    text = container.read_text().replace(
        'return {"key_cache": Provide(provide_key_cache, sync_to_thread=False)}',
        f'return {{"key_cache": Provide(provide_key_cache, sync_to_thread=False), "surveys": Provide(provide_request_service, use_cache={cached}, sync_to_thread=False)}}',
    )
    container.write_text(
        text + "\nfrom app.features.surveys.service import provide_request_service\n"
    )
    route(app_copy, "return None", "surveys: NamedDependency[service.RequestService]")
    assert bool(findings(app_copy, "FF-R2-004")) is cached


def test_uncached_key_cache_provider_returns_lifespan_owned_handle(app_copy):
    route(app_copy, "return key_cache", "key_cache: NamedDependency[object]")
    graph = Project(app_copy).execution()
    entries = [entry for entry in graph.entries if entry.phase == "dependency"]
    assert any(
        entry.symbol == "app.integrations.key_cache.provide_key_cache"
        for entry in entries
    )
    assert not findings(app_copy, "FF-R2-003")
    assert not findings(app_copy, "FF-R2-004")


def test_repeated_retrieval_crosses_service_helper_and_await(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        from app.features.surveys import repository
        async def load(session, survey_id):
            return await repository.get(session, survey_id)
        async def submit(session, survey_id):
            first = await load(session, survey_id)
            second = await repository.get(session, survey_id)
            return first, second
    """,
    )
    route(
        app_copy,
        "return await service.submit(core_session, survey_id)",
        "core_session: NamedDependency[AsyncSession], survey_id: int",
    )
    found = findings(app_copy, "FF-R6-001")
    assert len(found) == 1 and found[0].path == SERVICE


@pytest.mark.parametrize(
    "middle", ["await session.commit()", "unknown(first)", "survey_id = 99"]
)
def test_cross_call_read_is_invalidated(app_copy, middle):
    append(
        app_copy,
        SERVICE,
        """
        from app.features.surveys import repository
        async def load(session, survey_id):
            return await repository.get(session, survey_id)
    """,
    )
    append(
        app_copy,
        SERVICE,
        f"async def submit(session, survey_id):\n    first = await load(session, survey_id)\n    {middle}\n    second = await repository.get(session, survey_id)\n    return first, second\n",
    )
    route(
        app_copy,
        "return await service.submit(core_session, survey_id)",
        "core_session: NamedDependency[AsyncSession], survey_id: int",
    )
    assert not findings(app_copy, "FF-R6-001")


def test_guard_grant_propagates_and_plain_grant_annotation_proves_nothing(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        from app.api.guards.permissions import repository
        async def submit(grant, session):
            return await repository.get_grant(session, grant.sub, grant.project_id, grant.survey_id)
    """,
    )
    route(
        app_copy,
        "return await service.submit(request.state.permission, core_session)",
        "request: Request, core_session: NamedDependency[AsyncSession]",
    )
    assert len(findings(app_copy, "FF-R5-002")) == 1
    source = (
        (app_copy / SERVICE)
        .read_text()
        .replace("grant.project_id, grant.survey_id", "999, grant.survey_id")
    )
    (app_copy / SERVICE).write_text(source)
    assert not findings(app_copy, "FF-R5-002")


def test_missing_guard_and_changed_security_contract_are_distinct(app_copy):
    routes = app_copy / ROUTES
    routes.write_text(
        routes.read_text().replace("guards=[require_permission]", "guards=[]")
    )
    assert len(findings(app_copy, "FF-R5-004")) == 1
    graph = Project(app_copy).execution()
    survey = next(
        entry
        for entry in graph.entries
        if entry.symbol == "app.features.surveys.routes.get_survey"
    )
    assert survey.guarantees == ("authenticated identity",)


@pytest.mark.parametrize("change", ["delegate", "application_state"])
def test_permission_delegate_requires_reviewed_code_and_configured_state(
    app_copy, change
):
    if change == "delegate":
        source = app_copy / "app/api/guards/permissions/guard.py"
        source.write_text(
            source.read_text().replace(
                "await permission_guard(connection, handler)", "return None"
            )
        )
    else:
        source = app_copy / "app/core/app.py"
        source.write_text(
            source.read_text().replace(
                'state=State({"permission_guard": coordinator.build_guards()}),',
                "state=State(),",
            )
        )
    graph = Project(app_copy).execution()
    survey = next(
        entry
        for entry in graph.entries
        if entry.symbol == "app.features.surveys.routes.get_survey"
    )
    assert survey.guarantees == ("authenticated identity",)
    assert any(
        issue.target == "app.api.guards.permissions.guard.require_permission"
        for issue in graph.coverage
    )


def test_modified_authentication_never_seeds_reviewed_guarantees(app_copy):
    middleware = app_copy / "app/api/middleware/authentication.py"
    middleware.write_text(
        middleware.read_text().replace(
            "if not isinstance(subject, str) or not subject:", "if False:"
        )
    )
    graph = Project(app_copy).execution()
    survey = next(
        entry
        for entry in graph.entries
        if entry.symbol == "app.features.surveys.routes.get_survey"
    )
    assert survey.guarantees == ()
    assert any("guarantee withheld" in issue.reason for issue in graph.coverage)


def test_worker_main_is_job_context_without_api_guarantees(app_copy):
    worker = app_copy / "app/workers/semantic_job.py"
    worker.write_text(
        "import asyncio\nasync def main():\n    return 1\nif __name__ == '__main__':\n    asyncio.run(main())\n"
    )
    graph = Project(app_copy).execution()
    assert any(
        entry.phase == "worker" and entry.lifetime == "job" for entry in graph.entries
    )


def test_git_regression_and_graph_json_expose_shared_analysis(app_copy, capsys):
    append(
        app_copy,
        SERVICE,
        """
        async def submit(data):
            return SurveyRead.model_validate(data)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    result, _ = report(app_copy, "diff", "HEAD", [])
    assert any(
        item["rule"] == "FF-R5-001" for item in result["diagnostics"]["introduced"]
    )
    assert "semantic_analysis" in result
    assert main(["graph", "--root", str(app_copy), "--format", "json"]) == 0
    import json

    graph = json.loads(capsys.readouterr().out)
    assert graph["entries"] and graph["edges"] and "unresolved" in graph
    assert graph["complete"] is False


def test_closure_alias_mutation_invalidates_the_captured_object(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        async def submit(data):
            def mutate():
                data.id = None
            mutate()
            return SurveyRead.model_validate(data)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    assert not findings(app_copy, "FF-R5-001")


def test_opaque_callback_registration_withholds_callee_guarantees(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        async def submit(data):
            return SurveyRead.model_validate(data)
        def register_callback():
            external_register(submit)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    project = Project(app_copy)
    assert not [item for item in analyse(project) if item.rule == "FF-R5-001"]
    assert "app.features.surveys.service.submit" in project.execution().opaque_callbacks


def test_unrelated_parameters_are_distinct_read_keys(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        from app.features.surveys import repository
        async def probe(session, first_id, second_id):
            first = await repository.get(session, first_id)
            second = await repository.get(session, second_id)
            return first, second
    """,
    )
    assert not findings(app_copy, "FF-R6-001")


def test_unknown_decorator_cannot_establish_a_return_guarantee(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        @unknown_decorator
        def validate(raw):
            return SurveyRead.model_validate(raw)
        async def submit(data):
            value = validate(data)
            return SurveyRead.model_validate(value)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    assert not findings(app_copy, "FF-R5-001")
    assert any(
        "Decorator effects" in item.reason
        for item in Project(app_copy).execution().coverage
    )


def test_unawaited_coroutine_is_an_explicit_unknown_boundary(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        async def mutate(data):
            data.id = None
        async def submit(data):
            mutate(data)
            return SurveyRead.model_validate(data)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    assert not findings(app_copy, "FF-R5-001")
    assert any(
        "neither awaited" in item.reason
        for item in Project(app_copy).execution().coverage
    )


def test_key_cache_injection_exposes_resource_lifetime_separately(app_copy):
    route(app_copy, "return key_cache", "key_cache: NamedDependency[object]")
    graph = Project(app_copy).execution()
    edge = next(
        edge
        for edge in graph.edges
        if edge.kind == "injection" and edge.arguments[0][0] == "key_cache"
    )
    assert edge.result.lifetimes == ("application",)
    assert edge.result.owners == ("application",)


def test_custom_auth_exclusion_withholds_identity_and_authorization(app_copy):
    container = app_copy / "app/core/container.py"
    container.write_text(
        container.read_text().replace(
            "async_client=self.http,", "async_client=self.http, exclude='^/projects',"
        )
    )
    graph = Project(app_copy).execution()
    survey = next(
        entry
        for entry in graph.entries
        if entry.symbol == "app.features.surveys.routes.get_survey"
    )
    assert survey.guarantees == ()


def test_keyword_and_default_argument_bindings_preserve_identity(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        def relay(*, value, flag=True):
            if flag:
                return value
            return SurveyRead.model_construct(id=1, project_id=2)
        async def submit(data):
            return SurveyRead.model_validate(relay(value=data))
    """,
    )
    route(app_copy, "return await service.submit(data)")
    assert len(findings(app_copy, "FF-R5-001")) == 1


def test_early_return_preserves_a_read_on_the_continuing_path(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        from app.features.surveys import repository
        async def probe(session, survey_id):
            first = await repository.get(session, survey_id)
            if survey_id:
                return first
            second = await repository.get(session, survey_id)
            return first, second
    """,
    )
    assert len(findings(app_copy, "FF-R6-001")) == 1


def test_plain_grant_and_dto_annotations_establish_no_boundary_guarantee(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        from app.api.guards.permissions import repository
        from app.api.guards.permissions.tokens import Grant
        async def unbound(grant: Grant, session):
            return await repository.get_grant(session, grant.sub, grant.project_id, grant.survey_id)
        def unbound_data(data: SurveyRead):
            return SurveyRead.model_validate(data)
    """,
    )
    assert not findings(app_copy, "FF-R5-001")
    assert not findings(app_copy, "FF-R5-002")


def test_recursion_budget_does_not_preserve_a_validation_claim(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        def recursive(data):
            return recursive(data)
        async def submit(data):
            recursive(data)
            return SurveyRead.model_validate(data)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    assert not findings(app_copy, "FF-R5-001")
    assert any(
        "Recursive call" in item.reason
        for item in Project(app_copy).execution().coverage
    )


def test_local_property_effects_invalidate_the_receiver(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        class MutableInput(SurveyRead):
            @property
            def touch(self):
                self.id = None
        async def submit(data):
            data.touch
            return MutableInput.model_validate(data)
    """,
    )
    route(app_copy, "return await service.submit(data)", "data: service.MutableInput")
    assert not findings(app_copy, "FF-R5-001")


@pytest.mark.parametrize("bypass", ["options", "schema"])
def test_native_authentication_bypasses_do_not_seed_identity(app_copy, bypass):
    if bypass == "options":
        source = app_copy / ROUTES
        source.write_text(
            source.read_text()
            .replace(
                "from litestar import Router, get",
                "from litestar import Router, get, options",
            )
            .replace("@get(", "@options(")
        )
    else:
        source = app_copy / ROUTES
        source.write_text(
            source.read_text().replace("/projects/{project_id:int}/surveys", "/schema")
        )
    graph = Project(app_copy).execution()
    survey = next(
        entry
        for entry in graph.entries
        if entry.symbol == "app.features.surveys.routes.get_survey"
    )
    assert survey.guarantees == ()


def test_model_validate_preserves_alias_identity(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        async def submit(data):
            alias = SurveyRead.model_validate(data)
            alias.id = None
            return SurveyRead.model_validate(data)
    """,
    )
    route(app_copy, "return await service.submit(data)")
    found = findings(app_copy, "FF-R5-001")
    assert len(found) == 1
    assert found[0].anchor == "SurveyRead.model_validate(data)"
    source = (app_copy / SERVICE).read_text().splitlines()
    assert source[found[0].line - 1].strip().startswith("alias =")


def test_model_validate_cannot_repair_known_unchecked_instance(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        def probe():
            raw = SurveyRead.model_construct(id=None, project_id=1)
            data = SurveyRead.model_validate(raw)
            return SurveyRead.model_validate(data)
    """,
    )
    assert not findings(app_copy, "FF-R5-001")


def test_instance_access_to_classmethod_validates_its_argument(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        async def submit(data, raw):
            return data.model_validate(raw)
    """,
    )
    route(
        app_copy,
        "return await service.submit(data, raw)",
        "data: SurveyRead, raw: dict",
    )
    assert not findings(app_copy, "FF-R5-001")


def test_unknown_argument_does_not_select_a_validated_default(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        DEFAULT = SurveyRead(id=1, project_id=1)
        def helper(data=DEFAULT):
            return data
        async def submit(data):
            raw = unknown()
            return SurveyRead.model_validate(helper(raw))
    """,
    )
    route(app_copy, "return await service.submit(data)")
    assert not findings(app_copy, "FF-R5-001")


def test_base_schema_validation_does_not_repair_unchecked_subclass(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        class SurveyDetail(SurveyRead):
            pass
        def probe():
            raw = SurveyDetail.model_construct(id=None, project_id=1)
            data = SurveyRead.model_validate(raw)
            return SurveyRead.model_validate(data)
    """,
    )
    assert not findings(app_copy, "FF-R5-001")


def test_factory_lifetime_comes_from_its_real_caller(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        import httpx
        def make_http():
            return httpx.AsyncClient()
    """,
    )
    container = app_copy / "app/core/container.py"
    container.write_text(
        container.read_text().replace(
            "self.http = self.build_clients()", "self.http = make_http()"
        )
        + "\nfrom app.features.surveys.service import make_http\n"
    )
    assert not findings(app_copy, "FF-R2-001")
    route(app_copy, "return service.make_http()")
    assert findings(app_copy, "FF-R2-001")


def test_identity_data_retention_is_not_a_confirmed_resource_escape(app_copy):
    shared_service(
        app_copy,
        """
        class SurveyService:
            async def submit(self, identity):
                self.last_user = identity
    """,
    )
    route(
        app_copy,
        "return await surveys.submit(request.user)",
        "request: Request, surveys: NamedDependency[service.SurveyService]",
    )
    found = findings(app_copy, "FF-R2-003")
    assert found and all(item.severity == "warning" for item in found)
