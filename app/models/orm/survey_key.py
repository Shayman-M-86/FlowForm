"""Per-survey key material: docs/architecture/encryption-architecture-idea/03-key-hierarchy.md.

Append-only by version. New sessions use the newest unretired version; recovery
always uses the version a session recorded. A version cannot be deleted while a
session references it.
"""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import CoreBase
from app.models.schema.types import ProtocolVersion, SurveyId, SurveyKeyVersionId, Timestamp


class SurveyKeyVersion(CoreBase, kw_only=True):
    """One version of a survey's keys: its encryption pair and its linkage key.

    The two keys rotate together as one version but stay cryptographically
    independent, each with its own KMS key:

    - The encryption pair (PK_survey, SK_survey): the public key protects
      session private keys; the KMS-wrapped private key recovers them.
    - The linkage key (K_link): symmetric, KMS-wrapped, protects each session's
      random addressing secret (K_address).

    Rotating only one key still creates a new version, copying the other key's
    wrapped value unchanged (11-key-lifecycle.md).
    """

    __tablename__ = "survey_key_versions"

    # The project comes through the survey; key versions have no project rule of their own.
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, ForeignKey("surveys.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[SurveyKeyVersionId] = mapped_column(SmallInteger, nullable=False)
    # Fixes how both keys are wrapped and the KMS encryption context they use.
    protocol_version: Mapped[ProtocolVersion] = mapped_column(SmallInteger, nullable=False)
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    wrapped_private_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    wrapped_linkage_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Immutable KMS key references: a current alias cannot recover data after rotation.
    encryption_kms_key_arn: Mapped[str] = mapped_column(Text, nullable=False)
    linkage_kms_key_arn: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    # Set when new sessions stop selecting this version; it still serves recovery.
    retired_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    __table_args__ = (
        PrimaryKeyConstraint("survey_id", "version", name="pk_survey_key_versions"),
        CheckConstraint("version > 0", name="ck_survey_key_versions_version_valid"),
        CheckConstraint("protocol_version > 0", name="ck_survey_key_versions_protocol_version_valid"),
        CheckConstraint("octet_length(public_key) > 0", name="ck_survey_key_versions_public_key_len"),
        CheckConstraint("octet_length(wrapped_private_key) > 0", name="ck_survey_key_versions_wrapped_private_key_len"),
        CheckConstraint("octet_length(wrapped_linkage_key) > 0", name="ck_survey_key_versions_wrapped_linkage_key_len"),
        CheckConstraint(
            "char_length(btrim(encryption_kms_key_arn)) BETWEEN 1 AND 2048",
            name="ck_survey_key_versions_encryption_kms_key_arn_len",
        ),
        CheckConstraint(
            "char_length(btrim(linkage_kms_key_arn)) BETWEEN 1 AND 2048",
            name="ck_survey_key_versions_linkage_kms_key_arn_len",
        ),
    )
