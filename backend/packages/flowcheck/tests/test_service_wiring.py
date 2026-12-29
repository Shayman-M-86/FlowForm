"""FF-R3-018: every feature service class is a FeatureService that create_app
holds in a variable named after its dependency_key and passes to
provide_services."""

import pytest

pytest.importorskip("flowcheck")

from flowcheck.project import Project
from flowcheck.rules import analyse
from support import CONTAINER, KEY_CACHE_DEPENDENCY, ROUTES, SERVICE, append, feature_service, replace  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402
from test_semantics import findings  # noqa: E402

RULE = "FF-R3-018"


def evidence(root):
    found = findings(root, RULE)
    assert all(item.path == SERVICE for item in found)
    return [text for item in found for text in item.evidence]


def test_correct_wiring_is_clean(app_copy):
    feature_service(app_copy)
    assert evidence(app_copy) == []


def test_a_plain_class_in_a_service_module_is_reported(app_copy):
    append(app_copy, SERVICE, "class SurveyService:\n    pass\n")
    assert any("does not subclass FeatureService" in text for text in evidence(app_copy))


def test_a_missing_dependency_key_is_reported(app_copy):
    append(
        app_copy,
        SERVICE,
        "from app.api.services import FeatureService\nclass SurveyService(FeatureService):\n    pass\n",
    )
    assert any("does not set dependency_key" in text for text in evidence(app_copy))


def test_a_service_create_app_never_constructs_is_reported(app_copy):
    append(
        app_copy,
        SERVICE,
        'from app.api.services import FeatureService\nclass SurveyService(FeatureService):\n    dependency_key = "survey_service"\n',
    )
    assert any("never constructs SurveyService" in text for text in evidence(app_copy))


def test_a_variable_named_otherwise_is_reported(app_copy):
    feature_service(app_copy, variable="surveys")
    assert any("holds SurveyService in surveys, not in a variable named survey_service" in text for text in evidence(app_copy))


def test_a_service_not_passed_to_provide_services_is_reported(app_copy):
    feature_service(app_copy, register=False)
    assert any("does not pass it to provide_services" in text for text in evidence(app_copy))


def test_vararg_factory_closures_connect_routes_to_the_service_and_repository(app_copy):
    append(
        app_copy,
        SERVICE,
        """
        from app.api.services import FeatureService
        from app.features.surveys import repository
        class SurveyService(FeatureService):
            dependency_key = "survey_service"
            async def load(self, session, survey_id):
                return await repository.get(session, survey_id)
        class OtherService(FeatureService):
            dependency_key = "other_service"
            async def load(self, session, survey_id):
                return None
    """,
    )
    factories = app_copy / "app/core/factory_functions.py"
    factories.write_text(
        factories.read_text().split("def provide_services", 1)[0]
        + """
def provide_services(*services):
    return {service.dependency_key: Provide(_returning(service), sync_to_thread=False) for service in services}
def _returning(instance):
    return lambda: instance
"""
    )
    replace(
        app_copy,
        CONTAINER,
        "http = httpx.AsyncClient(timeout=5, follow_redirects=False)",
        "http = httpx.AsyncClient(timeout=5, follow_redirects=False)\n    survey_service = SurveyService()\n    other_service = OtherService()",
    )
    replace(app_copy, CONTAINER, KEY_CACHE_DEPENDENCY, KEY_CACHE_DEPENDENCY + " **provide_services(survey_service, other_service),")
    append(app_copy, CONTAINER, "from app.features.surveys.service import SurveyService, OtherService")
    (app_copy / ROUTES).write_text("""
from litestar import Router, get
from litestar.di import NamedDependency
from sqlalchemy.ext.asyncio import AsyncSession
from app.features.surveys.service import SurveyService
@get('/{survey_id:int}')
async def load(survey_id: int, survey_service: NamedDependency[SurveyService], core_session: NamedDependency[AsyncSession]):
    return await survey_service.load(core_session, survey_id)
router = Router('/surveys', route_handlers=[load])
""")
    project = Project(app_copy)
    try:
        graph = project.facts.graph
        route = "app.features.surveys.routes.load"
        service = "app.features.surveys.service.SurveyService.load"
        repository = "app.features.surveys.repository.get"
        assert graph.path(route, service) == [route, service]
        assert graph.path(route, repository) == [route, service, repository]
        assert not graph.path(route, "app.features.surveys.service.OtherService.load")
        assert not [f for f in analyse(project, {"FF-R8-001"}) if f.symbol in {"SurveyService.load", "get"}]
    finally:
        project.close()
