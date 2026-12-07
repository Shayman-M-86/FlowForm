from app.core.errors import NotFoundError


class SurveyNotFoundError(NotFoundError):
    detail = "The survey does not exist."


class MemberNotFoundError(NotFoundError):
    detail = "The project member does not exist."


class SurveyRoleNotFoundError(NotFoundError):
    detail = "The survey role does not exist."


class SurveyMemberNotFoundError(NotFoundError):
    detail = "The member has no role on this survey."
