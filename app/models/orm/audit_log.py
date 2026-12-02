from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.types import AuditLogId, Timestamp, UserId

if TYPE_CHECKING:
    from app.models.orm.user import User


class AuditLog(CoreBase, kw_only=True):
    """Immutable record of a user action on a named entity."""

    __tablename__ = "audit_logs"

    id: Mapped[AuditLogId] = mapped_column(BigInteger, primary_key=True, init=False)
    user_id: Mapped[UserId | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    # Polymorphic: the id of whichever entity entity_type names.
    entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, default=None)
    # The column is "metadata", a name Declarative reserves for the attribute.
    log_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"),
        nullable=True,
        default=None,
    )
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    user: Mapped[User | None] = relationship("User", foreign_keys=[user_id], init=False)
