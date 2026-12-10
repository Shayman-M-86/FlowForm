"""Authorised callers recover one locator and decrypt one snapshot.

This capability does not grant access; API callers enforce current result
permissions before passing records. Cleanup uses only locator(), not decrypt().
"""

from cbor2 import CBORDecodeError
from cryptography.exceptions import InvalidTag

from app.capabilities.encryption.errors import InvalidProtectedMaterialError, SubmissionUnavailable
from app.capabilities.encryption.keys import HybridPrivateKey
from app.capabilities.encryption.snapshots import decrypt_snapshot, key_context, locator_context, open_locator, suite
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.models.orm import EncryptedResponse, SubmissionSession, SurveyKeyVersion
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.types import ResponseLocator


class ResponseRecovery:
    def __init__(self, keys: SurveyKeys, namespace: str) -> None:
        self.keys, self.namespace = keys, namespace

    async def locator(self, record: SubmissionSession, key: SurveyKeyVersion, *, linkage: bytes | None = None) -> ResponseLocator:
        if record.store_namespace != self.namespace:
            raise SubmissionUnavailable("Historical response namespace is not configured")
        linkage = await self.keys.linkage(key) if linkage is None else linkage
        info = locator_context(self.keys.environment, record.survey_id, record.id, record.key_version, record.protocol_version)
        try:
            locator = open_locator(record.protected_response_locator, linkage, info)
            if len(locator) != 32:
                raise ValueError("invalid locator")
        except (InvalidTag, ValueError) as error:
            raise InvalidProtectedMaterialError from error
        return ResponseLocator(locator)

    async def decrypt(
        self,
        record: SubmissionSession,
        key: SurveyKeyVersion,
        row: EncryptedResponse,
        locator: ResponseLocator,
        *,
        survey_private: HybridPrivateKey | None = None,
    ) -> SubmissionSnapshot:
        if row.protocol_version != record.protocol_version or row.response_locator != locator:
            raise InvalidProtectedMaterialError
        if len(row.encrypted_payload) < 1136:
            raise InvalidProtectedMaterialError
        survey_private = await self.keys.private(key) if survey_private is None else survey_private
        info = key_context(self.keys.environment, record.survey_id, record.id, record.key_version, record.protocol_version, record.session_public_key)
        try:
            raw_private = suite(record.protocol_version).decrypt(record.protected_private_key, survey_private.hpke_private_key(), info=info)
            private = HybridPrivateKey.from_private_bytes(raw_private)
            if private.public_bytes() != record.session_public_key:
                raise ValueError("recovered recipient differs")
            return decrypt_snapshot(row.encrypted_payload, private, record.protocol_version, record.store_namespace, locator, row.revision)
        except (InvalidTag, ValueError, CBORDecodeError) as error:
            raise InvalidProtectedMaterialError from error
