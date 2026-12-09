from app.core.errors import AuthenticationRequiredError, ForbiddenError


class InvalidSurveyAccessError(AuthenticationRequiredError):
    detail = "The survey access token is invalid or expired."


class SurveyAccessAccountError(ForbiddenError):
    detail = "This survey access was granted to a different account."


class SurveyAccessWindowError(ForbiddenError):
    detail = "This link has expired."
