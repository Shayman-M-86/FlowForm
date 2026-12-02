from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase, TimestampMixin
from app.models.schema.enums import ResponseStoreType
from app.models.schema.types import ProjectId, ResponseStoreId, ResponseStoreName, UserId

if TYPE_CHECKING:
    from app.models.orm.project import Project
    from app.models.orm.user import User


class ResponseStore(TimestampMixin, CoreBase, kw_only=True):
    """A destination for survey response payloads."""

    __tablename__ = "response_stores"

    id: Mapped[ResponseStoreId] = mapped_column(BigInteger, primary_key=True, init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[ResponseStoreName] = mapped_column(Text, nullable=False)
    store_type: Mapped[ResponseStoreType] = mapped_column(Text, nullable=False)
    # Where to find the connection details (e.g. a secret reference), never the credentials themselves.
    connection_reference: Mapped[dict[str, Any]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False, default=True)
    created_by_user_id: Mapped[UserId | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (UniqueConstraint("project_id", "id", name="uq_response_stores_project_id_id"),)

    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], init=False)
    created_by: Mapped[User | None] = relationship("User", foreign_keys=[created_by_user_id], init=False)
