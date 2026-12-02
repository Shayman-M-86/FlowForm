from app.core.errors import ApplicationError


class UnknownProtocolVersionError(ApplicationError):
    """A stored or signed protocol_version names no profile this build supports.

    Reported as a server error: versions come from core rows and signed
    tokens, so an unknown one means a deployment or data problem, not bad input.
    """
