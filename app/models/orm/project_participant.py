from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.types import ParticipantId, ProjectId, SubjectId, SubjectIdentityId, Timestamp

if TYPE_CHECKING:
    from app.models.orm.project import Project
    from app.models.orm.project_subject import ProjectSubject, ProjectSubjectIdentity


class ProjectParticipant(CoreBase, kw_only=True):
    """A subject enrolled in a project under a specific identity.

    A participant always carries both a subject and one of that subject's
    identities (enforced by a composite FK), so a survey link can reach a
    subject and identity through the participant alone.
    """

    __tablename__ = "project_participants"

    id: Mapped[ParticipantId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    project_subject_id: Mapped[SubjectId] = mapped_column(Uuid, nullable=False)
    identity_id: Mapped[SubjectIdentityId] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("project_id", "project_subject_id", name="uq_project_participants_project_subject"),
        # Target of survey_links' assigned participant FK.
        UniqueConstraint("project_id", "id", name="uq_project_participants_project_id_id"),
        ForeignKeyConstraint(
            ["project_id", "project_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            ondelete="CASCADE",
            name="fk_project_participants_subject_same_project",
        ),
        # The participant's identity must belong to the participant's subject in the same project.
        ForeignKeyConstraint(
            ["project_id", "project_subject_id", "identity_id"],
            [
                "project_subject_identities.project_id",
                "project_subject_identities.project_subject_id",
                "project_subject_identities.id",
            ],
            ondelete="CASCADE",
            name="fk_project_participants_identity_same_subject",
        ),
    )

    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], init=False)
    subject: Mapped[ProjectSubject] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, project_subject_id],
        overlaps="project",
        init=False,
    )
    identity: Mapped[ProjectSubjectIdentity] = relationship(
        "ProjectSubjectIdentity",
        foreign_keys=[project_id, project_subject_id, identity_id],
        overlaps="project,subject",
        init=False,
    )
