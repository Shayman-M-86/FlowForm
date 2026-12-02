"""Response database: docs/architecture/encryption-architecture-idea/08-data-architecture.md."""

from sqlalchemy import CheckConstraint, LargeBinary, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import ResponseBase
from app.models.schema.types import AnswerLocator


class EncryptedAnswer(ResponseBase, kw_only=True):
    """The current encrypted answer for one answer slot, at its signed locator.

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
    ciphertext_format_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # Allowlisted HPKE suite (04-encryption-protocol.md).
    hpke_profile: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # HPKE encapsulation output; fresh for every write, including overwrites.
    enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Encrypted answer payload with its AEAD tag, bound to this locator.
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)

    __table_args__ = (
        CheckConstraint("octet_length(answer_locator) = 32", name="ck_encrypted_answers_answer_locator_len"),
        CheckConstraint("ciphertext_format_version > 0", name="ck_encrypted_answers_ciphertext_format_version_valid"),
        CheckConstraint("hpke_profile > 0", name="ck_encrypted_answers_hpke_profile_valid"),
        CheckConstraint("octet_length(enc) > 0", name="ck_encrypted_answers_enc_len"),
        CheckConstraint("octet_length(ciphertext) > 0", name="ck_encrypted_answers_ciphertext_len"),
    )
