from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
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
from app.models.schema.enums import SurveyLinkAssignmentSource, SurveyLinkType
from app.models.schema.types import (
    ParticipantId,
    ProjectId,
    SurveyId,
    SurveyLinkId,
    SurveyLinkName,
    SurveyLinkToken,
    Timestamp,
)

if TYPE_CHECKING:
    from app.models.orm.project import Project
    from app.models.orm.project_participant import ProjectParticipant
    from app.models.orm.survey import Survey


class SurveyLink(CoreBase, kw_only=True):
    """Bearer-token link granting survey access.

    project_id is stored directly so the database can prove the link, its survey,
    and its assigned participant all belong to the same project. A link's assigned
    subject and email are not stored here — they are reached by joining through
    the assigned participant.
    """

    __tablename__ = "survey_links"

    id: Mapped[SurveyLinkId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    name: Mapped[SurveyLinkName] = mapped_column(Text, nullable=False)
    token: Mapped[SurveyLinkToken] = mapped_column(Text, nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False, default=True)
    link_type: Mapped[SurveyLinkType] = mapped_column(Text, server_default=text("'general'"), nullable=False, default="general")
    # How the assignment was created ('manual' | 'automated'). Informational only.
    assignment_source: Mapped[SurveyLinkAssignmentSource] = mapped_column(Text, nullable=False)
    # The sole assignment. A participant resolves to a subject AND an identity,
    # so the link reaches both through this column alone.
    assigned_participant_id: Mapped[ParticipantId | None] = mapped_column(Uuid, nullable=True, default=None)
    expires_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    used_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    emailed_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("survey_id", "id", name="uq_survey_links_survey_id_id"),
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="CASCADE",
            name="fk_survey_links_survey_same_project",
        ),
        # RESTRICT is intentional: deleting the participant must not silently
        # turn an assigned link into a general reusable one.
        ForeignKeyConstraint(
            ["project_id", "assigned_participant_id"],
            ["project_participants.project_id", "project_participants.id"],
            ondelete="RESTRICT",
            name="fk_survey_links_assigned_participant_same_project",
        ),
    )

    survey: Mapped[Survey] = relationship("Survey", foreign_keys=[project_id, survey_id], overlaps="project", init=False)
    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], overlaps="survey", init=False)
    assigned_participant: Mapped[ProjectParticipant | None] = relationship(
        "ProjectParticipant",
        foreign_keys=[project_id, assigned_participant_id],
        overlaps="project,survey",
        init=False,
    )
