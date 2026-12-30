"""Inspect asyncpg constraint failures without parsing driver messages."""

from collections.abc import Generator, Mapping
from contextlib import contextmanager

from asyncpg.exceptions import IntegrityConstraintViolationError


def violated_constraint(error: IntegrityConstraintViolationError) -> str | None:
    return error.as_dict().get("constraint_name")


@contextmanager
def constraint_errors(errors: Mapping[str, type[Exception] | Exception]) -> Generator[None]:
    """Raise the error mapped to the violated constraint; leave other failures unchanged."""
    try:
        yield
    except IntegrityConstraintViolationError as error:
        failure = errors.get(violated_constraint(error) or "")
        if failure is None:
            raise
        raise failure from error
