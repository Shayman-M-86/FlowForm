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
    LinkageKeyVersion,
    ProjectId,
    ResponseStoreId,
    SubjectId,
    SubmissionSessionId,
    SurveyId,
    SurveyKeyVersion,
    SurveyLinkId,
    SurveyVersionId,
    Timestamp,
)

if TYPE_CHECKING:
    from app.models.orm.project_subject import ProjectSubject
    from app.models.orm.response_store import ResponseStore
    from app.models.orm.survey import Survey, SurveyVersion
    from app.models.orm.survey_key import SurveyEncryptionKeyVersion, SurveyLinkageKeyVersion
    from app.models.orm.survey_link import SurveyLink


class SubmissionSession(CoreBase, kw_only=True):
    """One respondent attempt against one immutable survey version."""

    __tablename__ = "submission_sessions"

    id: Mapped[SubmissionSessionId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    # Pinned: its question UUIDs are needed to re-derive every answer locator.
    survey_version_id: Mapped[SurveyVersionId] = mapped_column(BigInteger, nullable=False)
    # The logical response-store namespace signed into the session JWT and
    # resolved through local routing; never a DSN in the token.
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

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        # Targets of same-project, same-survey and same-subject composite FKs.
        UniqueConstraint("project_id", "id", name="uq_submission_sessions_project_id_id"),
        UniqueConstraint("id", "survey_id", name="uq_submission_sessions_id_survey_id"),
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
    keys: Mapped[SubmissionSessionKeys | None] = relationship(
        "SubmissionSessionKeys",
        foreign_keys="[SubmissionSessionKeys.session_id, SubmissionSessionKeys.survey_id]",
        back_populates="session",
        overlaps="encryption_key,linkage_key",
        init=False,
    )


class SubmissionSessionKeys(CoreBase, kw_only=True):
    """A session's protected recovery material, committed with the session.

    Holds the session public key, its private key protected by HPKE to the
    survey public key, and the random addressing secret protected under the
    survey linkage key, with every version needed to recover them later.

    Deletion order (11-key-lifecycle.md): delete the session's response rows
    using this material first, then this row, then the session. RESTRICT on the
    session FK stops a cascade from destroying the only way to find those rows.
    """

    __tablename__ = "submission_session_keys"

    session_id: Mapped[SubmissionSessionId] = mapped_column(Uuid, primary_key=True)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)

    # Answer encryption (04-encryption-protocol.md), pinned for the session.
    session_public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    hpke_profile: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    answer_format_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    validation_profile_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    # SK_session, HPKE-sealed to the survey public key of encryption_key_version.
    encryption_key_version: Mapped[SurveyKeyVersion] = mapped_column(SmallInteger, nullable=False)
    protected_private_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    private_key_encapsulation: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    private_key_protection_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    # K_address, AES-256-GCM-sealed under K_link of linkage_key_version (05-cryptographic-linkage.md).
    linkage_key_version: Mapped[LinkageKeyVersion] = mapped_column(SmallInteger, nullable=False)
    protected_addressing_secret: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    addressing_secret_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    addressing_secret_protection_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    addressing_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "survey_id"],
            ["submission_sessions.id", "submission_sessions.survey_id"],
            ondelete="RESTRICT",
            name="fk_submission_session_keys_session_same_survey",
        ),
        # Both key versions must belong to the session's own survey.
        ForeignKeyConstraint(
            ["survey_id", "encryption_key_version"],
            ["survey_encryption_key_versions.survey_id", "survey_encryption_key_versions.key_version"],
            ondelete="RESTRICT",
            name="fk_submission_session_keys_encryption_key_same_survey",
        ),
        ForeignKeyConstraint(
            ["survey_id", "linkage_key_version"],
            ["survey_linkage_key_versions.survey_id", "survey_linkage_key_versions.linkage_version"],
            ondelete="RESTRICT",
            name="fk_submission_session_keys_linkage_key_same_survey",
        ),
        CheckConstraint("octet_length(session_public_key) > 0", name="ck_submission_session_keys_session_public_key_len"),
        CheckConstraint("octet_length(protected_private_key) > 0", name="ck_submission_session_keys_protected_private_key_len"),
        CheckConstraint("octet_length(private_key_encapsulation) > 0", name="ck_submission_session_keys_private_key_encapsulation_len"),
        CheckConstraint("octet_length(protected_addressing_secret) > 0", name="ck_submission_session_keys_protected_addressing_secret_len"),
        # Fresh 96-bit AES-GCM nonce for the addressing-secret protection only.
        CheckConstraint("octet_length(addressing_secret_nonce) = 12", name="ck_submission_session_keys_addressing_secret_nonce_len"),
        CheckConstraint(
            "hpke_profile > 0 AND answer_format_version > 0 AND validation_profile_version > 0"
            " AND private_key_protection_version > 0 AND addressing_secret_protection_version > 0 AND addressing_version > 0",
            name="ck_submission_session_keys_versions_valid",
        ),
    )

    session: Mapped[SubmissionSession] = relationship(
        "SubmissionSession",
        foreign_keys=[session_id, survey_id],
        back_populates="keys",
        overlaps="encryption_key,linkage_key",
        init=False,
    )
    encryption_key: Mapped[SurveyEncryptionKeyVersion] = relationship(
        "SurveyEncryptionKeyVersion",
        foreign_keys=[survey_id, encryption_key_version],
        overlaps="session,keys,linkage_key",
        init=False,
    )
    linkage_key: Mapped[SurveyLinkageKeyVersion] = relationship(
        "SurveyLinkageKeyVersion",
        foreign_keys=[survey_id, linkage_key_version],
        overlaps="session,keys,encryption_key",
        init=False,
    )
