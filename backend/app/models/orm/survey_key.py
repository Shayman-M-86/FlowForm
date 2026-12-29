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
    Index,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import CoreBase
from app.models.schema.types import ProtocolVersion, SurveyId, SurveyKeyVersionId, Timestamp


class SurveyKeyVersion(CoreBase, kw_only=True):
    """One version of a survey's keys: its hybrid encryption pair and its hybrid linkage pair.

    The two keys rotate together as one version but stay cryptographically
    independent, each with its own KMS key:

    - The hybrid post-quantum encryption pair (PK_survey, SK_survey; X-Wing
      preferred): the public key hybrid-HPKE-protects complete session private
      material; the KMS-wrapped private material recovers it.
    - The hybrid linkage pair (PK_link, SK_link): the public key
      hybrid-HPKE-protects each session's random response locator; the
      KMS-wrapped private key recovers it.

    Session start uses only the two public keys, so it needs no KMS call.

    Key and payload sizes come from the row's protocol profile; the old fixed
    32-byte classical sizes no longer apply, so only non-empty checks live here.

    Rotating only one pair still creates a new version, copying the other
    pair's public key and wrapped private key unchanged (11-key-lifecycle.md).
    """

    __tablename__ = "survey_key_versions"

    # The project comes through the survey; key versions have no project rule of their own.
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, ForeignKey("surveys.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[SurveyKeyVersionId] = mapped_column(SmallInteger, nullable=False)
    # Fixes how both keys are wrapped and the KMS encryption context they use.
    protocol_version: Mapped[ProtocolVersion] = mapped_column(SmallInteger, nullable=False)
    # Complete hybrid public key (both components) in the profile's representation.
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Complete hybrid private material (both components), as an unmodified KMS ciphertext blob.
    wrapped_private_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Complete hybrid PK_link, in the same representation as public_key.
    linkage_public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Complete hybrid SK_link material, as an unmodified KMS ciphertext blob.
    wrapped_linkage_private_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Immutable KMS key references: a current alias cannot recover data after rotation.
    encryption_kms_key_arn: Mapped[str] = mapped_column(Text, nullable=False)
    linkage_kms_key_arn: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)
    # Set when new sessions stop selecting this version; it still serves recovery.
    retired_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    __table_args__ = (
        PrimaryKeyConstraint("survey_id", "version", name="pk_survey_key_versions"),
        # One active version per survey. Sessions that start at the same time on a
        # survey without keys all try to insert one; the first wins and the rest read it.
        Index("uq_survey_key_versions_active", "survey_id", unique=True, postgresql_where=text("retired_at IS NULL")),
        CheckConstraint("version > 0", name="ck_survey_key_versions_version_valid"),
        CheckConstraint("protocol_version > 0", name="ck_survey_key_versions_protocol_version_valid"),
        CheckConstraint("octet_length(public_key) > 0", name="ck_survey_key_versions_public_key_len"),
        CheckConstraint("octet_length(wrapped_private_key) > 0", name="ck_survey_key_versions_wrapped_private_key_len"),
        CheckConstraint("octet_length(linkage_public_key) > 0", name="ck_survey_key_versions_linkage_public_key_len"),
        CheckConstraint("octet_length(wrapped_linkage_private_key) > 0", name="ck_survey_key_versions_wrapped_linkage_private_key_len"),
        CheckConstraint(
            "char_length(btrim(encryption_kms_key_arn)) BETWEEN 1 AND 2048",
            name="ck_survey_key_versions_encryption_kms_key_arn_len",
        ),
        CheckConstraint(
            "char_length(btrim(linkage_kms_key_arn)) BETWEEN 1 AND 2048",
            name="ck_survey_key_versions_linkage_kms_key_arn_len",
        ),
    )
