from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKeyConstraint, Text, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.orm.base import CoreBase
from app.models.schema.types import AnswerSlotId, FieldReadableId, SubmissionSessionId, SurveyFieldUuid, SurveyVersionId

if TYPE_CHECKING:
    from app.models.orm.submission_session import SubmissionSession


class SubmissionAnswerSlot(CoreBase, kw_only=True):
    """Stable core-side pointer for one submission session/field answer."""

    __tablename__ = "submission_answer_slots"

    id: Mapped[AnswerSlotId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    submission_session_id: Mapped[SubmissionSessionId] = mapped_column(Uuid, nullable=False)
    survey_version_id: Mapped[SurveyVersionId] = mapped_column(BigInteger, nullable=False)
    # Field membership is checked against the version document, not a node table.
    field_uuid: Mapped[SurveyFieldUuid] = mapped_column(Uuid, nullable=False)
    field_id: Mapped[FieldReadableId | None] = mapped_column(Text, nullable=True, default=None)

    __table_args__ = (
        # One slot per session and field; upserts conflict on this constraint.
        UniqueConstraint("submission_session_id", "field_uuid", name="uq_submission_answer_slots_session_field"),
        ForeignKeyConstraint(
            ["submission_session_id", "survey_version_id"],
            ["submission_sessions.id", "submission_sessions.survey_version_id"],
            ondelete="CASCADE",
            name="fk_submission_answer_slots_session_version",
        ),
    )

    session: Mapped[SubmissionSession] = relationship("SubmissionSession", foreign_keys=[submission_session_id], init=False)
