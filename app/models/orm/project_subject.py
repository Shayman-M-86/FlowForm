from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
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
from app.models.schema.types import (
    Email,
    ProjectId,
    SubjectCode,
    SubjectId,
    SubjectName,
    SubjectTokenId,
    Timestamp,
    UserId,
)

if TYPE_CHECKING:
    from app.models.orm.project import Project


class ProjectSubject(CoreBase, kw_only=True):
    """One person within a project, however they arrived and whatever is known
    about them: an anonymous respondent, an account holder, an applicant or an
    enrolled participant are states of the same row. It is a participant while
    ``enrolled_at`` is set.

    Recognition tokens, links, sessions and IP observations attach around it.
    """

    __tablename__ = "project_subjects"

    id: Mapped[SubjectId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    subject_code: Mapped[SubjectCode] = mapped_column(Text, nullable=False)
    name: Mapped[SubjectName | None] = mapped_column(Text, nullable=True, default=None)
    # Where to reach the person; not a credential, and not kept in step with any account email.
    contact_email: Mapped[Email | None] = mapped_column(Text, nullable=True, default=None)
    # The account the person signs in with; their subjects outlive it.
    user_id: Mapped[UserId | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, default=None)
    enrolled_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    # Null: this is the canonical subject. Set: this subject is an alias of the canonical one.
    canonical_subject_id: Mapped[SubjectId | None] = mapped_column(Uuid, nullable=True, default=None)
    # Both flags exist only for the alias key below: an alias (is_alias) may
    # point only at a subject that is canonical (is_canonical).
    is_canonical: Mapped[bool] = mapped_column(Boolean, Computed("canonical_subject_id IS NULL", persisted=True), init=False)
    is_alias: Mapped[bool] = mapped_column(Boolean, Computed("canonical_subject_id IS NOT NULL", persisted=True), init=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_project_subjects_project_id_id"),
        UniqueConstraint("project_id", "subject_code", name="uq_project_subjects_project_subject_code"),
        # One subject per account in a project (several NULLs are distinct).
        # A single start statement can move an account between two subjects.
        # Check uniqueness at statement end, regardless of UPDATE row order.
        UniqueConstraint("project_id", "user_id", name="uq_project_subjects_project_user", deferrable=True),
        # Aliases are one hop deep, so no chain or cycle can form. The database
        # refuses inconsistent merges; start also locks their roots in UUID order.
        # Re-pointing a subject and its aliases in one statement passes,
        # because the key is checked when the statement ends.
        UniqueConstraint("project_id", "id", "is_canonical", name="uq_project_subjects_project_id_id_canonical"),
        ForeignKeyConstraint(
            ["project_id", "canonical_subject_id", "is_alias"],
            ["project_subjects.project_id", "project_subjects.id", "project_subjects.is_canonical"],
            ondelete="RESTRICT",
            name="fk_project_subjects_canonical_subject",
        ),
        # The account stays with the canonical subject. A merge that races an
        # account being bound to its source fails here and does not drop the account.
        CheckConstraint("canonical_subject_id IS NULL OR user_id IS NULL", name="ck_project_subjects_alias_has_no_account"),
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

    tokens: Mapped[list[ProjectSubjectToken]] = relationship(
        "ProjectSubjectToken",
        foreign_keys="[ProjectSubjectToken.project_subject_id]",
        back_populates="subject",
        viewonly=True,
        init=False,
    )


class ProjectSubjectToken(CoreBase, kw_only=True):
    """Reusable recognition-token hash reconnecting a browser to a stable subject.

    Spans surveys in one project. token_hash is a lowercase hex SHA-256 digest;
    the raw token is never stored.
    """

    __tablename__ = "project_subject_tokens"

    id: Mapped[SubjectTokenId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    # The project comes through the subject; tokens have no project rule of their own.
    project_subject_id: Mapped[SubjectId] = mapped_column(Uuid, ForeignKey("project_subjects.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    revoked_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    subject: Mapped[ProjectSubject] = relationship(
        "ProjectSubject",
        foreign_keys=[project_subject_id],
        back_populates="tokens",
        init=False,
    )
