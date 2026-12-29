from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.enums import ProjectMemberStatus
from app.models.schema.types import (
    MembershipId,
    ProjectId,
    ProjectName,
    ProjectRoleId,
    RoleDescription,
    RoleName,
    Slug,
    Timestamp,
    UserId,
)

if TYPE_CHECKING:
    from app.models.orm.permission import Permission
    from app.models.orm.survey_role import SurveyMembershipRole
    from app.models.orm.user import User


# Pure join table — no extra columns
project_role_permissions = Table(
    "project_role_permissions",
    CoreBase.metadata,
    Column(
        "role_id",
        BigInteger,
        ForeignKey("project_roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "permission_id",
        Integer,
        ForeignKey("permissions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class Project(CoreBase, kw_only=True):
    """A top-level container for surveys, roles, and memberships."""

    __tablename__ = "projects"

    id: Mapped[ProjectId] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    name: Mapped[ProjectName] = mapped_column(Text, nullable=False)
    slug: Mapped[Slug] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[UserId | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    __table_args__ = (UniqueConstraint("slug", name="uq_projects_slug"),)

    created_by: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[created_by_user_id],
        back_populates="owned_projects",
        init=False,
    )

    memberships: Mapped[list[ProjectMembership]] = relationship("ProjectMembership", back_populates="project", init=False)


class ProjectRole(CoreBase, kw_only=True):
    """A named role scoped to a project, with an assigned permission set."""

    __tablename__ = "project_roles"

    id: Mapped[ProjectRoleId] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[RoleName] = mapped_column(Text, nullable=False)
    description: Mapped[RoleDescription | None] = mapped_column(Text, nullable=True, default=None)
    is_system_role: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_project_roles_project_id_id"),
        UniqueConstraint("project_id", "name", name="uq_project_roles_project_name"),
    )

    permissions: Mapped[list[Permission]] = relationship("Permission", secondary=project_role_permissions, init=False)


class ProjectMembership(CoreBase, kw_only=True):
    """Associates a user with a project, optionally assigning a role."""

    __tablename__ = "project_memberships"

    id: Mapped[MembershipId] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    user_id: Mapped[UserId] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[ProjectRoleId | None] = mapped_column(BigInteger, nullable=True, default=None)
    status: Mapped[ProjectMemberStatus] = mapped_column(Text, nullable=False, server_default=text("'active'"), default="active")
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_project_memberships_project_id_id"),
        UniqueConstraint("user_id", "project_id", name="uq_project_memberships_user_project"),
        CheckConstraint("status IN ('active', 'suspended')", name="ck_project_memberships_status_valid"),
        # One FK checks both that the role exists and that it is in this project;
        # deleting the role clears only role_id.
        ForeignKeyConstraint(
            ["project_id", "role_id"],
            ["project_roles.project_id", "project_roles.id"],
            ondelete="SET NULL (role_id)",
            name="fk_project_memberships_role_same_project",
        ),
    )

    user: Mapped[User] = relationship("User", foreign_keys=[user_id], back_populates="project_memberships", init=False)
    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], back_populates="memberships", init=False)
    role: Mapped[ProjectRole | None] = relationship("ProjectRole", foreign_keys=[project_id, role_id], overlaps="project,memberships", init=False)

    survey_roles: Mapped[list[SurveyMembershipRole]] = relationship(
        "SurveyMembershipRole",
        back_populates="membership",
        overlaps="survey,role,membership_roles",
        init=False,
    )
