"""Response database: docs/architecture/encryption-architecture-idea/08-data-architecture.md."""

from sqlalchemy import BigInteger, CheckConstraint, LargeBinary, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import ResponseBase
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision


class EncryptedResponse(ResponseBase, kw_only=True):
    """The latest accepted complete answer snapshot of one submission, at its random locator.

    Every save replaces the whole row. No envelope, session, survey, question,
    recipient key, fingerprint, token id or timestamp is stored; question
    identities, answer states and values are encrypted together in the payload.

    Saves are one conditional upsert by locator that applies only when the
    incoming revision is strictly greater than the stored one (gaps allowed;
    equal or lower changes nothing). Recovery reads by the locator it opens
    from the core session.

    Each response store is its own namespace, so the locator alone is the key.
    A physical table shared by several namespaces would need
    (store_namespace, response_locator) instead.
    """

    __tablename__ = "encrypted_responses"

    response_locator: Mapped[ResponseLocator] = mapped_column(LargeBinary, primary_key=True)
    # The immutable profile: hybrid HPKE suite, snapshot format and framing (04-encryption-protocol.md).
    protocol_version: Mapped[ProtocolVersion] = mapped_column(SmallInteger, nullable=False)
    # Cleartext so SQL can compare it inside the upsert; also bound into the HPKE
    # context, so a changed revision fails authentication on recovery.
    revision: Mapped[SnapshotRevision] = mapped_column(BigInteger, nullable=False)
    # Opaque to the database: the hybrid HPKE encapsulation followed by the
    # ciphertext and its AEAD tag. There is no nonce: HPKE derives it from the
    # fresh encapsulation of every write.
    encrypted_payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (
        CheckConstraint("octet_length(response_locator) = 32", name="ck_encrypted_responses_response_locator_len"),
        CheckConstraint("protocol_version > 0", name="ck_encrypted_responses_protocol_version_valid"),
        CheckConstraint("revision > 0", name="ck_encrypted_responses_revision_valid"),
        CheckConstraint("octet_length(encrypted_payload) > 0", name="ck_encrypted_responses_encrypted_payload_len"),
    )
