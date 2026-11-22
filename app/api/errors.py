from litestar.plugins.problem_details import (
    ProblemDetailsConfig,
    ProblemDetailsException,
    ProblemDetailsPlugin,
)
from litestar.status_codes import HTTP_503_SERVICE_UNAVAILABLE

from app.features.health.errors import DatabaseUnavailableError


def database_unavailable(_: DatabaseUnavailableError) -> ProblemDetailsException:
    return ProblemDetailsException(
        status_code=HTTP_503_SERVICE_UNAVAILABLE,
        title="Service Unavailable",
        detail="A required database is unavailable.",
    )


def problem_details_plugin() -> ProblemDetailsPlugin:
    return ProblemDetailsPlugin(
        ProblemDetailsConfig(
            enable_for_all_http_exceptions=True,
            exception_to_problem_detail_map={
                DatabaseUnavailableError: database_unavailable,
            },
        )
    )
