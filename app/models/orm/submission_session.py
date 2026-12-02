from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    LargeBinary,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.enums import SubmissionEventType, SubmissionSessionStatus
from app.models.schema.types import (
    LinkageKeyVersionNumber,
    ProjectId,
    ResponseStoreId,
    SubjectId,
    SubmissionEventId,
    SubmissionSessionId,
    SurveyFieldUuid,
    SurveyId,
    SurveyLinkId,
    SurveyVersionId,
    Timestamp,
)

if TYPE_CHECKING:
    from app.models.orm.project_subject import ProjectSubject
    from app.models.orm.response_store import ResponseStore
    from app.models.orm.survey import Survey, SurveyVersion
    from app.models.orm.survey_link import SurveyLink


class SubmissionSession(CoreBase, kw_only=True):
    """One respondent survey attempt, used to derive response-side locators."""

    __tablename__ = "submission_sessions"

    id: Mapped[SubmissionSessionId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    survey_version_id: Mapped[SurveyVersionId] = mapped_column(BigInteger, nullable=False)
    response_store_id: Mapped[ResponseStoreId] = mapped_column(
        BigInteger,
        ForeignKey("response_stores.id", ondelete="RESTRICT"),
        nullable=False,
    )
    link_id: Mapped[SurveyLinkId | None] = mapped_column(
        Uuid,
        ForeignKey("survey_links.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    project_subject_id: Mapped[SubjectId | None] = mapped_column(
        Uuid,
        ForeignKey("project_subjects.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    browser_session_token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    linkage_key_version: Mapped[LinkageKeyVersionNumber] = mapped_column(
        SmallInteger,
        ForeignKey("linkage_key_versions.version"),
        nullable=False,
    )
    session_status: Mapped[SubmissionSessionStatus] = mapped_column(
        Text,
        server_default=text("'in_progress'"),
        nullable=False,
        default="in_progress",
    )
    started_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    completed_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    expires_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), nullable=False)
    last_activity_at: Mapped[Timestamp] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        init=False,
    )

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("id", "survey_version_id", name="uq_submission_sessions_id_survey_version_id"),
        UniqueConstraint("project_id", "id", name="uq_submission_sessions_project_id_id"),
        UniqueConstraint("id", "project_subject_id", name="uq_submission_sessions_id_project_subject_id"),
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="CASCADE",
            name="fk_submission_sessions_survey_same_project",
        ),
        ForeignKeyConstraint(
            ["survey_id", "survey_version_id"],
            ["survey_versions.survey_id", "survey_versions.id"],
            ondelete="RESTRICT",
            name="fk_submission_sessions_version_same_survey",
        ),
        ForeignKeyConstraint(
            ["project_id", "response_store_id"],
            ["response_stores.project_id", "response_stores.id"],
            name="fk_submission_sessions_store_same_project",
        ),
        ForeignKeyConstraint(
            ["survey_id", "link_id"],
            ["survey_links.survey_id", "survey_links.id"],
            name="fk_submission_sessions_link_same_survey",
        ),
        ForeignKeyConstraint(
            ["project_id", "project_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            name="fk_submission_sessions_project_subject_same_project",
        ),
    )

    link: Mapped[SurveyLink | None] = relationship("SurveyLink", foreign_keys=[link_id], overlaps="survey", init=False)
    project_subject: Mapped[ProjectSubject | None] = relationship(
        "ProjectSubject",
        foreign_keys=[project_subject_id],
        overlaps="survey",
        init=False,
    )
    response_store: Mapped[ResponseStore] = relationship("ResponseStore", foreign_keys=[response_store_id], init=False)
    survey: Mapped[Survey] = relationship("Survey", foreign_keys=[project_id, survey_id], init=False)
    survey_version: Mapped[SurveyVersion] = relationship("SurveyVersion", foreign_keys=[survey_version_id], init=False)


class SubmissionEvent(CoreBase, kw_only=True):
    """Core-side analytics event for a respondent survey session."""

    __tablename__ = "submission_events"

    id: Mapped[SubmissionEventId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    session_id: Mapped[SubmissionSessionId] = mapped_column(Uuid, nullable=False)
    survey_version_id: Mapped[SurveyVersionId] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[SubmissionEventType] = mapped_column(Text, nullable=False)
    field_uuid: Mapped[SurveyFieldUuid | None] = mapped_column(Uuid, nullable=True, default=None)
    # The column is "metadata", a name Declarative reserves for the attribute.
    event_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
        default=None,
    )
    received_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        CheckConstraint("metadata IS NULL OR jsonb_typeof(metadata) = 'object'", name="ck_submission_events_metadata_is_object"),
        ForeignKeyConstraint(
            ["session_id", "survey_version_id"],
            ["submission_sessions.id", "submission_sessions.survey_version_id"],
            ondelete="CASCADE",
            name="fk_submission_events_session_version",
        ),
    )

    session: Mapped[SubmissionSession] = relationship("SubmissionSession", foreign_keys=[session_id], init=False)
