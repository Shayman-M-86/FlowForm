"""provide_services: each service is held in a variable named after its key."""

import pytest

from app.api.services import FeatureService
from app.core.factory_functions import provide_services


class Surveys(FeatureService):
    dependency_key = "survey_service"


def test_each_service_is_registered_from_a_variable_named_after_its_key():
    survey_service = Surveys()
    assert set(provide_services(survey_service)) == {"survey_service"}
    surveys = Surveys()
    with pytest.raises(ValueError, match="variable named survey_service"):
        provide_services(surveys)
    with pytest.raises(ValueError, match="variable named survey_service"):
        provide_services(Surveys())
