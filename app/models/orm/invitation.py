from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.enums import ProjectInvitationStatus
from app.models.schema.types import (
    Email,
    InvitationId,
    InvitationMessage,
    ProjectId,
    ProjectRoleId,
    Timestamp,
    UserId,
)

if TYPE_CHECKING:
    from app.models.orm.project import Project, ProjectRole
    from app.models.orm.user import User


class ProjectInvitation(CoreBase, kw_only=True):
    """A pending or historical invitation to join a project, keyed by email."""

    __tablename__ = "project_invitations"

    id: Mapped[InvitationId] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    project_id: Mapped[ProjectId] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE", name="project_invitations_project_id_fkey"), nullable=False
    )
    invited_email: Mapped[Email] = mapped_column(Text, nullable=False)
    role_id: Mapped[ProjectRoleId | None] = mapped_column(BigInteger, nullable=True, default=None)
    invited_by_user_id: Mapped[UserId | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    invite_message: Mapped[InvitationMessage | None] = mapped_column(Text, nullable=True, default=None)
    status: Mapped[ProjectInvitationStatus] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    expires_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    accepted_by_user_id: Mapped[UserId | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    accepted_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    # Hash of the emailed token; the raw token is never stored.
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        # Deleting the role clears only role_id.
        ForeignKeyConstraint(
            ["project_id", "role_id"],
            ["project_roles.project_id", "project_roles.id"],
            ondelete="SET NULL (role_id)",
            name="fk_project_invitations_role_same_project",
        ),
        # One pending invitation per address and project, whatever the case of
        # the address. Sending relies on it: ON CONFLICT DO NOTHING against it.
        Index(
            "uq_project_invitations_pending_email",
            "project_id",
            func.lower(text("invited_email")),
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], init=False)
    role: Mapped[ProjectRole | None] = relationship("ProjectRole", foreign_keys=[project_id, role_id], overlaps="project", init=False)
    invited_by: Mapped[User | None] = relationship("User", foreign_keys=[invited_by_user_id], init=False)
    accepted_by: Mapped[User | None] = relationship("User", foreign_keys=[accepted_by_user_id], init=False)
