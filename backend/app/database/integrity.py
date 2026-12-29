"""Inspect asyncpg constraint failures without parsing driver messages."""

from collections.abc import Generator, Mapping
from contextlib import contextmanager

from asyncpg.exceptions import IntegrityConstraintViolationError
from sqlalchemy.exc import IntegrityError


def violated_constraint(error: IntegrityError | IntegrityConstraintViolationError) -> str | None:
    """The named integrity constraint, or None for an unrecognized driver error."""
    if isinstance(error, IntegrityConstraintViolationError):
        return error.as_dict().get("constraint_name")
    cause = error.orig.__cause__ if error.orig is not None else None
    return cause.as_dict().get("constraint_name") if isinstance(cause, IntegrityConstraintViolationError) else None


@contextmanager
def constraint_errors(errors: Mapping[str, type[Exception] | Exception]) -> Generator[None]:
    """Raise the error mapped to the violated constraint; leave other failures unchanged."""
    try:
        yield
    except (IntegrityError, IntegrityConstraintViolationError) as error:
        failure = errors.get(violated_constraint(error) or "")
        if failure is None:
            raise
        raise failure from error
