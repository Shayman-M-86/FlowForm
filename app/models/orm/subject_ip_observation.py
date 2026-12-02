from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    String,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.types import IpAddress, IpObservationId, ProjectId, SubjectId, SubmissionSessionId, Timestamp

if TYPE_CHECKING:
    from app.models.orm.project import Project
    from app.models.orm.project_subject import ProjectSubject
    from app.models.orm.submission_session import SubmissionSession


class SubjectIpObservation(CoreBase, kw_only=True):
    """Project-scoped IP observation tied to a subject, a session, or both.

    IP addresses are identifying core metadata and must never cross into the
    response database; the application applies an explicit retention policy.
    """

    __tablename__ = "subject_ip_observations"

    id: Mapped[IpObservationId] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    project_subject_id: Mapped[SubjectId | None] = mapped_column(Uuid, nullable=True, default=None)
    submission_session_id: Mapped[SubmissionSessionId | None] = mapped_column(Uuid, nullable=True, default=None)
    # INET on PostgreSQL, text elsewhere.
    ip_address: Mapped[IpAddress] = mapped_column(String().with_variant(INET(), "postgresql"), nullable=False)
    observed_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "project_subject_id"],
            ["project_subjects.project_id", "project_subjects.id"],
            ondelete="CASCADE",
            name="fk_subject_ip_observations_subject_same_project",
        ),
        ForeignKeyConstraint(
            ["project_id", "submission_session_id"],
            ["submission_sessions.project_id", "submission_sessions.id"],
            ondelete="CASCADE",
            name="fk_subject_ip_observations_session_same_project",
        ),
        # When both are set, the observation's subject must be the session's subject.
        # Composite FKs are MATCH SIMPLE: skipped when either column is null, which
        # is intended for anonymous sessions and session-less observations.
        ForeignKeyConstraint(
            ["submission_session_id", "project_subject_id"],
            ["submission_sessions.id", "submission_sessions.project_subject_id"],
            name="fk_subject_ip_observations_session_subject_match",
        ),
    )

    project: Mapped[Project] = relationship("Project", foreign_keys=[project_id], overlaps="subject,session", init=False)
    subject: Mapped[ProjectSubject | None] = relationship(
        "ProjectSubject",
        foreign_keys=[project_id, project_subject_id],
        overlaps="project,session",
        init=False,
    )
    session: Mapped[SubmissionSession | None] = relationship(
        "SubmissionSession",
        foreign_keys=[project_id, submission_session_id],
        overlaps="project,subject",
        init=False,
    )
