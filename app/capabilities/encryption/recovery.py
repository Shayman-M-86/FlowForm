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
from app.models.schema.recovery import LinkageKey, LocatorMaterial, RecoveryKey, SessionMaterial
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.stored_response import StoredResponse
from app.models.schema.types import ResponseLocator


class ResponseRecovery:
    def __init__(self, keys: SurveyKeys, namespace: str) -> None:
        self.keys, self.namespace = keys, namespace

    async def locator(self, record: LocatorMaterial, key: LinkageKey, *, linkage: HybridPrivateKey | None = None) -> ResponseLocator:
        if record.store_namespace != self.namespace:
            raise SubmissionUnavailable("Historical response namespace is not configured")
        linkage = await self.keys.linkage(key) if linkage is None else linkage
        info = locator_context(self.keys.environment, record.survey_id, record.id, record.key_version, record.protocol_version)
        try:
            locator = open_locator(record.protected_response_locator, linkage, record.protocol_version, info)
        except (InvalidTag, ValueError) as error:
            raise InvalidProtectedMaterialError from error
        return ResponseLocator(locator)

    async def decrypt(
        self,
        record: SessionMaterial,
        key: RecoveryKey,
        row: StoredResponse,
        locator: ResponseLocator,
        *,
        survey_private: HybridPrivateKey | None = None,
    ) -> SubmissionSnapshot:
        survey_private = await self.keys.private(key) if survey_private is None else survey_private
        info = key_context(self.keys.environment, record.survey_id, record.id, record.key_version, record.protocol_version, record.session_public_key)
        try:
            raw_private = suite(record.protocol_version).decrypt(record.protected_private_key, survey_private.hpke_private_key(), info=info)
            private = HybridPrivateKey.from_private_bytes(raw_private)
            return decrypt_snapshot(row.encrypted_payload, private, record.protocol_version, record.store_namespace, locator, row.revision)
        except (InvalidTag, ValueError, CBORDecodeError) as error:
            raise InvalidProtectedMaterialError from error
