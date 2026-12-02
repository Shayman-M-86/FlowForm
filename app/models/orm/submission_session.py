"""Respondent sessions: docs/architecture/encryption-architecture-idea/08-data-architecture.md.

Core holds the session, its pinned survey version, and the protected material
needed to recover its answers. The response database holds no session row:
answer saves write only there, so nothing here changes when an answer is saved.
"""

from typing import TYPE_CHECKING

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.types import (
    ProjectId,
    ProtocolVersion,
    ResponseStoreId,
    SubjectId,
    SubmissionSessionId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyVersionId,
    Timestamp,
)

if TYPE_CHECKING:
    from app.models.orm.project_subject import ProjectSubject
    from app.models.orm.response_store import ResponseStore
    from app.models.orm.survey import Survey, SurveyVersion
    from app.models.orm.survey_key import SurveyKeyVersion
    from app.models.orm.survey_link import SurveyLink


class SubmissionSession(CoreBase, kw_only=True):
    """One respondent attempt against one immutable survey version, with its recovery material.

    The key columns are written in the same insert as the session, before any
    credential is issued, and never change afterwards.

    Deletion order (11-key-lifecycle.md): delete the session's response rows
    using its key material first, then the session. The survey and project FKs
    are RESTRICT so a cascade cannot destroy the only way to find those rows.
    """

    __tablename__ = "submission_sessions"

    id: Mapped[SubmissionSessionId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    # Pinned: its question UUIDs are needed to re-derive every answer locator.
    survey_version_id: Mapped[SurveyVersionId] = mapped_column(BigInteger, nullable=False)
    # The logical response-store namespace signed into the session JWT and
    # resolved through local routing; never a DSN in the token.
    response_store_id: Mapped[ResponseStoreId] = mapped_column(BigInteger, nullable=False)
    link_id: Mapped[SurveyLinkId | None] = mapped_column(Uuid, nullable=True, default=None)
    project_subject_id: Mapped[SubjectId | None] = mapped_column(Uuid, nullable=True, default=None)
    session_status: Mapped[SubmissionSessionStatus] = mapped_column(
        Text,
        server_default=text("'in_progress'"),
        nullable=False,
        default="in_progress",
    )
    started_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    completed_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    # After this, core refuses credential renewal. Issued credentials expire on their own clocks.
    expires_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), nullable=False)

    # Recovery material. The survey key version both secrets are protected under.
    key_version: Mapped[SurveyKeyVersionId] = mapped_column(SmallInteger, nullable=False)
    # The protocol profile pinned for the session: HPKE suite, answer and
    # validation formats, key-protection formats and addressing derivation.
    protocol_version: Mapped[ProtocolVersion] = mapped_column(SmallInteger, nullable=False)
    # PK_session, also carried in the session JWT; answers are encrypted to it.
    session_public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # SK_session HPKE-sealed to the survey public key (profile 1: enc (32) || ciphertext, 80 bytes).
    protected_private_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # K_address AES-256-GCM-sealed under K_link (profile 1: nonce (12) || ciphertext, 60 bytes).
    protected_addressing_secret: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        # Targets of same-project and same-subject composite FKs.
        UniqueConstraint("project_id", "id", name="uq_submission_sessions_project_id_id"),
        UniqueConstraint("id", "project_subject_id", name="uq_submission_sessions_id_project_subject_id"),
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="RESTRICT",
            name="fk_submission_sessions_survey_same_project",
        ),
        ForeignKeyConstraint(
            ["survey_id", "survey_version_id"],
            ["survey_versions.survey_id", "survey_versions.id"],
            ondelete="RESTRICT",
            name="fk_submission_sessions_version_same_survey",
        ),
        # The key version must belong to the session's own survey.
        ForeignKeyConstraint(
            ["survey_id", "key_version"],
            ["survey_key_versions.survey_id", "survey_key_versions.version"],
            ondelete="RESTRICT",
            name="fk_submission_sessions_key_version_same_survey",
        ),
        ForeignKeyConstraint(
            ["project_id", "response_store_id"],
            ["response_stores.project_id", "response_stores.id"],
            ondelete="RESTRICT",
            name="fk_submission_sessions_store_same_project",
        ),
        ForeignKeyConstraint(
            ["survey_id", "link_id"],
            ["survey_links.survey_id", "survey_links.id"],
            ondelete="SET NULL (link_id)",
            name="fk_submission_sessions_link_same_survey",
        ),
        ForeignKeyConstraint(
            ["project_id", "project_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            ondelete="SET NULL (project_subject_id)",
            name="fk_submission_sessions_project_subject_same_project",
        ),
        CheckConstraint("protocol_version > 0", name="ck_submission_sessions_protocol_version_valid"),
        CheckConstraint("octet_length(session_public_key) > 0", name="ck_submission_sessions_session_public_key_len"),
        CheckConstraint("octet_length(protected_private_key) > 0", name="ck_submission_sessions_protected_private_key_len"),
        CheckConstraint("octet_length(protected_addressing_secret) > 0", name="ck_submission_sessions_protected_addressing_secret_len"),
    )

    link: Mapped[SurveyLink | None] = relationship(
        "SurveyLink",
        foreign_keys=[survey_id, link_id],
        overlaps="survey,survey_key_version",
        init=False,
    )
    project_subject: Mapped[ProjectSubject | None] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, project_subject_id],
        overlaps="survey,response_store",
        init=False,
    )
    response_store: Mapped[ResponseStore] = relationship(
        "ResponseStore",
        foreign_keys=[project_id, response_store_id],
        overlaps="survey,project_subject",
        init=False,
    )
    survey: Mapped[Survey] = relationship("Survey", foreign_keys=[project_id, survey_id], init=False)
    survey_version: Mapped[SurveyVersion] = relationship("SurveyVersion", foreign_keys=[survey_version_id], init=False)
    survey_key_version: Mapped[SurveyKeyVersion] = relationship(
        "SurveyKeyVersion",
        foreign_keys=[survey_id, key_version],
        overlaps="survey,link",
        init=False,
    )
