"""Base class for feature services instantiated in ``create_app``.

Subclasses must provide ``dependency_key``, the name routes receive the
instance under:

    class SurveyService(FeatureService):
        dependency_key = "survey_service"
"""

from typing import ClassVar, Protocol


class FeatureService(Protocol):
    dependency_key: ClassVar[str]
