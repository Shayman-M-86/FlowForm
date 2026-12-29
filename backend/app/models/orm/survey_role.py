from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.types import MembershipId, ProjectId, RoleDescription, RoleName, SurveyId, SurveyRoleId, Timestamp

if TYPE_CHECKING:
    from app.models.orm.permission import Permission
    from app.models.orm.project import ProjectMembership
    from app.models.orm.survey import Survey

# Pure join table — no extra columns
survey_role_permissions = Table(
    "survey_role_permissions",
    CoreBase.metadata,
    Column(
        "role_id",
        BigInteger,
        ForeignKey("survey_roles.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "permission_id",
        Integer,
        ForeignKey("permissions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class SurveyRole(CoreBase, kw_only=True):
    """A survey-level role override scoped to a project."""

    __tablename__ = "survey_roles"

    id: Mapped[SurveyRoleId] = mapped_column(BigInteger, primary_key=True, init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[RoleName] = mapped_column(Text, nullable=False)
    description: Mapped[RoleDescription | None] = mapped_column(Text, nullable=True, default=None)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_survey_roles_project_id_id"),
        UniqueConstraint("project_id", "name", name="uq_survey_roles_project_id_name"),
    )

    permissions: Mapped[list[Permission]] = relationship("Permission", secondary=survey_role_permissions, init=False)

    membership_roles: Mapped[list[SurveyMembershipRole]] = relationship(
        "SurveyMembershipRole",
        back_populates="role",
        overlaps="survey,membership",
        init=False,
    )


class SurveyMembershipRole(CoreBase, kw_only=True):
    """Assigns a survey-level role to a project membership for a specific survey."""

    __tablename__ = "survey_membership_roles"

    project_id: Mapped[ProjectId] = mapped_column(BigInteger, nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, primary_key=True)
    membership_id: Mapped[MembershipId] = mapped_column(BigInteger, primary_key=True)
    role_id: Mapped[SurveyRoleId] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="CASCADE",
            name="fk_survey_membership_roles_survey_same_project",
        ),
        ForeignKeyConstraint(
            ["project_id", "membership_id"],
            ["project_memberships.project_id", "project_memberships.id"],
            ondelete="CASCADE",
            name="fk_survey_membership_roles_membership_same_project",
        ),
        ForeignKeyConstraint(
            ["project_id", "role_id"],
            ["survey_roles.project_id", "survey_roles.id"],
            ondelete="CASCADE",
            name="fk_survey_membership_roles_role_same_project",
        ),
    )

    survey: Mapped[Survey] = relationship("Survey", overlaps="membership,role,membership_roles,survey_roles", init=False)
    membership: Mapped[ProjectMembership] = relationship(
        "ProjectMembership",
        back_populates="survey_roles",
        overlaps="survey,role,membership_roles",
        init=False,
    )
    role: Mapped[SurveyRole] = relationship(
        "SurveyRole",
        back_populates="membership_roles",
        overlaps="survey,membership,survey_roles",
        init=False,
    )
