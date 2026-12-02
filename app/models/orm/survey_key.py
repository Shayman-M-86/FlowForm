"""Per-survey key material: docs/architecture/encryption-architecture-idea/03-key-hierarchy.md.

Both tables are append-only by version. New sessions use the newest unretired
version; recovery always uses the version a session recorded. Rows cannot be
deleted while a session's recovery material references them.
"""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import CoreBase
from app.models.schema.types import LinkageKeyVersion, ProjectId, SurveyId, SurveyKeyVersion, Timestamp


class SurveyEncryptionKeyVersion(CoreBase, kw_only=True):
    """One version of a survey's encryption key pair (PK_survey, SK_survey).

    The public key protects session private keys at session creation; the
    private key, wrapped by AWS KMS, recovers them for authorised result reads.
    """

    __tablename__ = "survey_encryption_key_versions"

    project_id: Mapped[ProjectId] = mapped_column(BigInteger, nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    key_version: Mapped[SurveyKeyVersion] = mapped_column(SmallInteger, nullable=False)
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    wrapped_private_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Immutable KMS key reference: a current alias cannot recover data after rotation.
    kms_key_arn: Mapped[str] = mapped_column(Text, nullable=False)
    protection_format_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    kms_context_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    # Set when new sessions stop selecting this version; it still serves recovery.
    retired_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    __table_args__ = (
        PrimaryKeyConstraint("survey_id", "key_version", name="pk_survey_encryption_key_versions"),
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="CASCADE",
            name="fk_survey_encryption_key_versions_survey_same_project",
        ),
        CheckConstraint("key_version > 0", name="ck_survey_encryption_key_versions_key_version_valid"),
        CheckConstraint("octet_length(public_key) > 0", name="ck_survey_encryption_key_versions_public_key_len"),
        CheckConstraint("octet_length(wrapped_private_key) > 0", name="ck_survey_encryption_key_versions_wrapped_private_key_len"),
        CheckConstraint("char_length(btrim(kms_key_arn)) BETWEEN 1 AND 2048", name="ck_survey_encryption_key_versions_kms_key_arn_len"),
        CheckConstraint("protection_format_version > 0", name="ck_survey_encryption_key_versions_protection_format_valid"),
        CheckConstraint("kms_context_version > 0", name="ck_survey_encryption_key_versions_kms_context_version_valid"),
    )


class SurveyLinkageKeyVersion(CoreBase, kw_only=True):
    """One version of a survey's symmetric linkage key (K_link), wrapped by AWS KMS.

    K_link protects each session's random addressing secret (K_address). It is
    not the survey encryption pair and has no public half.
    """

    __tablename__ = "survey_linkage_key_versions"

    project_id: Mapped[ProjectId] = mapped_column(BigInteger, nullable=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, nullable=False)
    linkage_version: Mapped[LinkageKeyVersion] = mapped_column(SmallInteger, nullable=False)
    wrapped_linkage_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    kms_key_arn: Mapped[str] = mapped_column(Text, nullable=False)
    protection_format_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    kms_context_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    retired_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    __table_args__ = (
        PrimaryKeyConstraint("survey_id", "linkage_version", name="pk_survey_linkage_key_versions"),
        ForeignKeyConstraint(
            ["project_id", "survey_id"],
            ["surveys.project_id", "surveys.id"],
            ondelete="CASCADE",
            name="fk_survey_linkage_key_versions_survey_same_project",
        ),
        CheckConstraint("linkage_version > 0", name="ck_survey_linkage_key_versions_linkage_version_valid"),
        CheckConstraint("octet_length(wrapped_linkage_key) > 0", name="ck_survey_linkage_key_versions_wrapped_linkage_key_len"),
        CheckConstraint("char_length(btrim(kms_key_arn)) BETWEEN 1 AND 2048", name="ck_survey_linkage_key_versions_kms_key_arn_len"),
        CheckConstraint("protection_format_version > 0", name="ck_survey_linkage_key_versions_protection_format_valid"),
        CheckConstraint("kms_context_version > 0", name="ck_survey_linkage_key_versions_kms_context_version_valid"),
    )
