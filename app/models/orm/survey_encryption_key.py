from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    LargeBinary,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import CoreBase
from app.models.schema.types import ProjectId, SurveyId, SurveyKeyId, Timestamp


class SurveyEncryptionKey(CoreBase, kw_only=True):
    """KMS-wrapped survey branch key used to wrap session DEKs. One per survey."""

    __tablename__ = "survey_encryption_keys"

    id: Mapped[SurveyKeyId] = mapped_column(Uuid, primary_key=True, server_default=text("gen_random_uuid()"), init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    wrapped_survey_branch_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    kms_key_arn: Mapped[str] = mapped_column(Text, nullable=False)
    kms_context_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    # The unique constraint on (project_id, survey_id) also serves lookups by that pair.
    __table_args__ = (
        UniqueConstraint("survey_id", name="uq_survey_encryption_keys_survey"),
        UniqueConstraint("project_id", "survey_id", name="uq_survey_encryption_keys_project_survey"),
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="CASCADE",
            name="fk_survey_encryption_keys_survey_same_project",
        ),
        CheckConstraint("octet_length(wrapped_survey_branch_key) > 0", name="ck_survey_encryption_keys_wrapped_key_len"),
        CheckConstraint("char_length(btrim(kms_key_arn)) BETWEEN 1 AND 2048", name="ck_survey_encryption_keys_kms_key_arn_len"),
        CheckConstraint("kms_context_version > 0", name="ck_survey_encryption_keys_kms_context_version_valid"),
    )
