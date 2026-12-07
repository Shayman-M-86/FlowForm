from app.core.errors import ConflictError, NotFoundError


class ParticipantNotFoundError(NotFoundError):
    detail = "The participant does not exist."


class SubjectCodeConflictError(ConflictError):
    detail = "Another subject in the project has this subject code."
