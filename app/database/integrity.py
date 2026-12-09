"""Which foreign key an asyncpg integrity error violated, so repositories can
name what was missing, or what refused a delete, without parsing messages."""

from asyncpg.exceptions import ForeignKeyViolationError
from sqlalchemy.exc import IntegrityError


def foreign_key_violation(error: IntegrityError) -> ForeignKeyViolationError | None:
    cause = error.orig.__cause__ if error.orig is not None else None
    return cause if isinstance(cause, ForeignKeyViolationError) else None


def violated_foreign_key(error: IntegrityError) -> str | None:
    """The violated foreign key's constraint name; None when the error is another violation."""
    violation = foreign_key_violation(error)
    return violation.as_dict().get("constraint_name") if violation is not None else None


def blocked_by(error: IntegrityError, table: str) -> bool:
    """Whether a row of ``table`` referencing the deleted row refused the delete."""
    violation = foreign_key_violation(error)
    return violation is not None and violation.as_dict().get("table_name") == table
