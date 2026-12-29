from app.core.errors import ApplicationError, AuthenticationRequiredError, RejectedError, UnavailableError


class UnsupportedDefinitionError(RejectedError):
    detail = "The survey cannot be submitted under the supported validation profile."


class InvalidProtectedMaterialError(ApplicationError):
    detail = "Protected submission material could not be recovered."


class UnknownProtocolVersionError(ApplicationError):
    """A stored or signed protocol_version names no profile this build supports.

    Reported as a server error: versions come from core rows and signed
    tokens, so an unknown one means a deployment or data problem, not bad input.
    """


class MalformedKeyMaterialError(ApplicationError):
    """Stored or signed key bytes do not match the profile's key representation.

    Reported as a server error: key bytes come from core rows, recovered
    protected material or verified tokens, so a bad one is a data problem.
    """


class InvalidSubmissionCredential(AuthenticationRequiredError):
    detail = "The submission credential is invalid or expired."


class SubmissionUnavailable(UnavailableError):
    detail = "Submission encryption is not configured or is unavailable."
