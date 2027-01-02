from secrets import token_urlsafe
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.enums import SurveyLinkAssignmentSource
from app.models.schema.types import (
    ProjectId,
    SubjectId,
    SurveyId,
    SurveyLinkId,
    SurveyLinkName,
    Timestamp,
)

if TYPE_CHECKING:
    from app.models.orm.project import Project
    from app.models.orm.project_subject import ProjectSubject
    from app.models.orm.survey import Survey


class SurveyLink(CoreBase, kw_only=True):
    """Survey entry identified by a private code.

    project_id is stored directly so the database can prove the link, its survey,
    and its assigned subject all belong to the same project. The database only
    links the subject; the service decides who may be assigned one.
    """

    __tablename__ = "survey_links"

    id: Mapped[SurveyLinkId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    code: Mapped[str] = mapped_column(Text, default_factory=lambda: token_urlsafe(16), init=False, repr=False)
    name: Mapped[SurveyLinkName] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False, default=True)
    require_authentication: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    # How the assignment was created ('manual' | 'automated'). Informational only.
    assignment_source: Mapped[SurveyLinkAssignmentSource] = mapped_column(Text, nullable=False)
    # The sole assignment: the subject the link is for.
    assigned_subject_id: Mapped[SubjectId | None] = mapped_column(Uuid, nullable=True, default=None)
    expires_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    completion_count: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), default=0)
    emailed_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("code", name="uq_survey_links_code"),
        UniqueConstraint("survey_id", "id", name="uq_survey_links_survey_id_id"),
        CheckConstraint("completion_count >= 0 AND (assigned_subject_id IS NULL OR completion_count <= 1)", name="ck_survey_links_completions"),
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="CASCADE",
            name="fk_survey_links_survey_same_project",
        ),
        # RESTRICT is intentional: deleting the subject must not silently
        # turn an assigned link into a general reusable one.
        ForeignKeyConstraint(
            ["project_id", "assigned_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            ondelete="RESTRICT",
            name="fk_survey_links_assigned_subject_same_project",
        ),
    )

    survey: Mapped[Survey] = relationship("Survey", foreign_keys=[project_id, survey_id], overlaps="project", init=False)
    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], overlaps="survey", init=False)
    assigned_subject: Mapped[ProjectSubject | None] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, assigned_subject_id],
        overlaps="project,survey",
        init=False,
    )
