from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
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
from app.models.schema.enums import SubjectIdentityType, SubjectIdentityVerificationStatus
from app.models.schema.types import (
    Email,
    ProjectId,
    SubjectCode,
    SubjectId,
    SubjectIdentityId,
    SubjectTokenId,
    Timestamp,
    UserId,
)

if TYPE_CHECKING:
    from app.models.orm.project import Project
    from app.models.orm.user import User


class ProjectSubject(CoreBase, kw_only=True):
    """Stable project-scoped participant record.

    Identities, recognition tokens, links, sessions, and IP observations attach
    around it.
    """

    __tablename__ = "project_subjects"

    id: Mapped[SubjectId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    subject_code: Mapped[SubjectCode] = mapped_column(Text, nullable=False)
    # Null: this is the canonical subject. Set: this subject is an alias of the canonical one.
    canonical_subject_id: Mapped[SubjectId | None] = mapped_column(Uuid, nullable=True, default=None)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_project_subjects_project_id_id"),
        ForeignKeyConstraint(
            ["project_id", "canonical_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            ondelete="RESTRICT",
            name="fk_project_subjects_canonical_subject",
        ),
    )

    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], init=False)

    canonical_subject: Mapped[ProjectSubject | None] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, canonical_subject_id],
        remote_side=[project_id, id],
        viewonly=True,
        init=False,
    )

    aliases: Mapped[list[ProjectSubject]] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, canonical_subject_id],
        viewonly=True,
        init=False,
    )

    identities: Mapped[list[ProjectSubjectIdentity]] = relationship(
        "ProjectSubjectIdentity",
        foreign_keys="[ProjectSubjectIdentity.project_id, ProjectSubjectIdentity.project_subject_id]",
        back_populates="subject",
        viewonly=True,
        init=False,
    )

    tokens: Mapped[list[ProjectSubjectToken]] = relationship(
        "ProjectSubjectToken",
        foreign_keys="[ProjectSubjectToken.project_id, ProjectSubjectToken.project_subject_id]",
        back_populates="subject",
        viewonly=True,
        init=False,
    )


class ProjectSubjectIdentity(CoreBase, kw_only=True):
    """A revocable email or authenticated-user identity attached to a subject."""

    __tablename__ = "project_subject_identities"

    id: Mapped[SubjectIdentityId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    project_subject_id: Mapped[SubjectId] = mapped_column(Uuid, nullable=False)
    identity_type: Mapped[SubjectIdentityType] = mapped_column(Text, nullable=False)
    user_id: Mapped[UserId | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, default=None)
    normalized_email: Mapped[Email | None] = mapped_column(Text, nullable=True, default=None)
    verification_status: Mapped[SubjectIdentityVerificationStatus] = mapped_column(
        Text,
        server_default=text("'unverified'"),
        nullable=False,
        default="unverified",
    )
    verified_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    attached_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    revoked_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        # Target of project_participants' identity FK: proves an identity belongs
        # to a subject within the same project.
        UniqueConstraint("project_id", "project_subject_id", "id", name="uq_project_subject_identities_project_subject_id"),
        ForeignKeyConstraint(
            ["project_id", "project_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            ondelete="CASCADE",
            name="fk_project_subject_identities_subject_same_project",
        ),
        ForeignKeyConstraint(
            ["user_id", "normalized_email"],
            ["users.id", "users.email"],
            ondelete="CASCADE",
            onupdate="CASCADE",
            name="fk_project_subject_identities_user_email_matches",
        ),
    )

    subject: Mapped[ProjectSubject] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, project_subject_id],
        back_populates="identities",
        overlaps="project",
        init=False,
    )
    user: Mapped[User | None] = relationship("User", foreign_keys=[user_id], init=False)


class ProjectSubjectToken(CoreBase, kw_only=True):
    """Reusable recognition-token hash reconnecting a browser to a stable subject.

    Spans surveys in one project. token_hash is a lowercase hex SHA-256 digest;
    the raw token is never stored.
    """

    __tablename__ = "project_subject_tokens"

    id: Mapped[SubjectTokenId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    project_subject_id: Mapped[SubjectId] = mapped_column(Uuid, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    revoked_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "project_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            ondelete="CASCADE",
            name="fk_project_subject_tokens_subject_same_project",
        ),
    )

    subject: Mapped[ProjectSubject] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, project_subject_id],
        back_populates="tokens",
        overlaps="project",
        init=False,
    )
