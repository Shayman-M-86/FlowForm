"""provide_services: each service is held in a variable named after its key."""

import pytest

from app.api.services import FeatureService
from app.core.factory_functions import provide_services


class Surveys(FeatureService):
    dependency_key = "survey_service"


def test_feature_services_are_registered_under_their_keys():
    survey_service = Surveys()
    assert set(provide_services(survey_service)) == {"survey_service"}


def test_a_variable_named_otherwise_is_refused():
    surveys = Surveys()
    with pytest.raises(ValueError, match="variable named survey_service"):
        provide_services(surveys)


def test_a_service_passed_inline_is_refused():
    with pytest.raises(ValueError, match="variable named survey_service"):
        provide_services(Surveys())
