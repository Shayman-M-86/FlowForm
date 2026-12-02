from sqlalchemy import DateTime, func  # flowcheck: ignore[FF-C-005] the declarative bases every ORM model inherits
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedAsDataclass, mapped_column

from app.models.schema.types import Timestamp


class CoreBase(MappedAsDataclass, DeclarativeBase):
    """Base for projects, surveys, and other core entities."""


class ResponseBase(MappedAsDataclass, DeclarativeBase):
    """Base for survey response entities."""


class TimestampMixin(MappedAsDataclass):
    """Database-managed creation and update times."""

    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    updated_at: Mapped[Timestamp] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
        init=False,
    )
