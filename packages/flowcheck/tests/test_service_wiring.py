"""FF-R3-018: every feature service class is a FeatureService that create_app
holds in a variable named after its dependency_key and passes to
provide_services."""

import pytest

pytest.importorskip("flowcheck")

from support import SERVICE, append, feature_service  # noqa: E402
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
