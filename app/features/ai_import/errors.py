from app.core.errors import UnavailableError


class SurveyGenerationUnavailableError(UnavailableError):
    detail = "Survey generation is not configured."


class SurveyGenerationFailedError(UnavailableError):
    detail = "The survey generation provider could not produce a valid draft."
