"""Response database: docs/architecture/encryption-architecture-idea/08-data-architecture.md."""

from sqlalchemy import CheckConstraint, LargeBinary, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import ResponseBase
from app.models.schema.types import AnswerLocator, ProtocolVersion


class EncryptedAnswer(ResponseBase, kw_only=True):
    """The current encrypted answer to one question in one session, at its signed locator.

    Rows are independent: no envelope, session, survey, question, recipient key,
    token id or timestamp is stored, since any of those would group a session's
    rows. The question UUID and the answer state and value are inside the
    ciphertext. Saves upsert by locator (last committed write wins); recovery
    reads by locators it re-derives in core.

    Each response store is its own namespace, so the locator alone is the key.
    A physical table shared by several namespaces would need
    (store_namespace, answer_locator) instead.
    """

    __tablename__ = "encrypted_answers"

    answer_locator: Mapped[AnswerLocator] = mapped_column(LargeBinary, primary_key=True)
    # The protocol profile: HPKE suite, payload format and serialisation (04-encryption-protocol.md).
    protocol_version: Mapped[ProtocolVersion] = mapped_column(SmallInteger, nullable=False)
    # Opaque to the database: the HPKE encapsulation and the ciphertext with its
    # AEAD tag, serialised as the profile defines (profile 1: enc (32) || ciphertext).
    # There is no nonce: HPKE derives it from the shared secret behind enc, which
    # is fresh for every write.
    encrypted_payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (
        CheckConstraint("octet_length(answer_locator) = 32", name="ck_encrypted_answers_answer_locator_len"),
        CheckConstraint("protocol_version > 0", name="ck_encrypted_answers_protocol_version_valid"),
        CheckConstraint("octet_length(encrypted_payload) > 0", name="ck_encrypted_answers_encrypted_payload_len"),
    )
