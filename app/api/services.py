"""Feature services: instantiated once in ``create_app``, received by routes."""  # flowcheck: ignore[FF-C-005] every route receiving a service imports Service, and every service imports FeatureService

# Subclasses must provide ``dependency_key``, the name routes receive the
# instance under:
#
#     class SurveyService(FeatureService):
#         dependency_key = "survey_service"
#
# A route receives one as ``survey_service: Service[SurveyService]``. The
# instance is the application's own, so Litestar does not check its type on
# each request.
#
# Keep ``Service`` a ``TypeVar`` alias: Litestar 2 does not read the markers
# through a PEP 695 ``type`` alias (see ``app/database/sessions.py``).

from typing import ClassVar, Protocol, TypeVar

from litestar.di import NamedDependency
from litestar.params import SkipValidation

T = TypeVar("T")

Service = NamedDependency[SkipValidation[T]]


class FeatureService(Protocol):
    dependency_key: ClassVar[str]
