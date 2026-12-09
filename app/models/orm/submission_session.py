"""Respondent sessions: docs/architecture/encryption-architecture-idea/08-data-architecture.md.

Core holds the session, its pinned survey version, and the protected material
needed to recover its snapshot. The response database holds no session row and
session creation writes nothing there. Saves write only to the response
database, so nothing here changes when a snapshot is saved.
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
    from app.capabilities.encryption.material import SessionMaterial
    from app.models.orm.project_subject import ProjectSubject
    from app.models.orm.response_store import ResponseStore
    from app.models.orm.survey import Survey, SurveyVersion
    from app.models.orm.survey_key import SurveyKeyVersion
    from app.models.orm.survey_link import SurveyLink


class SubmissionSession(CoreBase, kw_only=True):
    """One respondent attempt against one immutable survey version, with its recovery material.

    The key and locator columns are written in the same insert as the session,
    before the submission JWT is returned, and never change afterwards. There is
    no participant resumption: a new attempt or browser gets a new session.

    Deletion order (11-key-lifecycle.md): wait for outstanding write JWTs to
    expire, open the locator and delete the response row, then the session. The
    survey and project FKs are RESTRICT so a cascade cannot destroy the only
    locator before that.
    """

    __tablename__ = "submission_sessions"

    id: Mapped[SubmissionSessionId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    # Pinned: the issuer compiles the JWT answer definitions from it, and
    # recovery needs it to interpret the decrypted snapshot.
    survey_version_id: Mapped[SurveyVersionId] = mapped_column(BigInteger, nullable=False)
    # The logical response-store namespace signed into the session JWT and
    # resolved through local routing; never a DSN in the token.
    response_store_id: Mapped[ResponseStoreId] = mapped_column(BigInteger, nullable=False)
    # Historical destination, independent of later edits to response-store configuration.
    store_namespace: Mapped[str] = mapped_column(Text, nullable=False)
    # Completion authority only: cannot read or resume answers, and is not a save credential.
    completion_token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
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
    # Observed at completion, not a promise that subsequent authorized saves are blocked.
    completion_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True, default=None)
    # Upper bound on write authority: no submission JWT for the session expires
    # later than this, so cleanup can select by it (10-execution-lifecycle.md).
    expires_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), nullable=False)

    # Recovery material. The survey key version both protected values are under.
    key_version: Mapped[SurveyKeyVersionId] = mapped_column(SmallInteger, nullable=False)
    # The immutable profile pinned for the session: hybrid HPKE suite, key
    # representations, snapshot and validation formats, key/locator protection.
    # Its response row must carry the same version.
    protocol_version: Mapped[ProtocolVersion] = mapped_column(SmallInteger, nullable=False)
    # Complete hybrid PK_session, also carried in the JWT; snapshots are encrypted to it.
    session_public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Complete hybrid SK_session material, hybrid-HPKE-sealed to PK_survey: enc || ciphertext.
    protected_private_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # The random 32-byte response locator, AES-256-GCM-sealed under K_link:
    # nonce (12) || ciphertext (32 + 16). Core never stores it in plaintext.
    protected_response_locator: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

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
        CheckConstraint("store_namespace ~ '^[a-zA-Z0-9_-]{1,64}$'", name="ck_submission_sessions_namespace_valid"),
        CheckConstraint("completion_token_hash ~ '^[a-f0-9]{64}$'", name="ck_submission_sessions_completion_hash_valid"),
        CheckConstraint("session_status IN ('in_progress', 'completed', 'abandoned')", name="ck_submission_sessions_status_valid"),
        CheckConstraint("expires_at > started_at", name="ck_submission_sessions_expiry_valid"),
        CheckConstraint("completion_revision IS NULL OR completion_revision > 0", name="ck_submission_sessions_completion_revision_valid"),
        CheckConstraint(
            "(session_status = 'completed' AND completed_at IS NOT NULL AND completion_revision IS NOT NULL) OR "
            "(session_status <> 'completed' AND completed_at IS NULL AND completion_revision IS NULL)",
            name="ck_submission_sessions_completion_valid",
        ),
        CheckConstraint("completed_at IS NULL OR completed_at >= started_at", name="ck_submission_sessions_completion_time_valid"),
        CheckConstraint("octet_length(session_public_key) > 0", name="ck_submission_sessions_session_public_key_len"),
        CheckConstraint("octet_length(protected_private_key) > 0", name="ck_submission_sessions_protected_private_key_len"),
        CheckConstraint("octet_length(protected_response_locator) > 0", name="ck_submission_sessions_protected_response_locator_len"),
    )

    @classmethod
    def create(
        cls,
        session_id: SubmissionSessionId,
        *,
        survey: Survey,
        version: SurveyVersion,
        store: ResponseStore,
        key: SurveyKeyVersion,
        material: SessionMaterial,
        subject: ProjectSubject,
        link: SurveyLink | None,
        store_namespace: str,
        completion_token_hash: str,
        started_at: Timestamp,
        expires_at: Timestamp,
    ) -> SubmissionSession:
        """A new in-progress session pinned to the version, store and key it was issued under."""
        record = cls(
            project_id=survey.project_id,
            survey_id=survey.id,
            survey_version_id=version.id,
            response_store_id=store.id,
            store_namespace=store_namespace,
            completion_token_hash=completion_token_hash,
            link_id=link.id if link else None,
            project_subject_id=subject.id,
            expires_at=expires_at,
            key_version=key.version,
            protocol_version=key.protocol_version,
            session_public_key=material.public_key,
            protected_private_key=material.protected_private_key,
            protected_response_locator=material.protected_locator,
        )
        record.id, record.started_at = session_id, started_at
        return record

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
