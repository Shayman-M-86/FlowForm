"""Create and recover survey secrets. Session start opens neither: it uses only public keys."""

from app.capabilities.encryption.errors import SubmissionUnavailable
from app.capabilities.encryption.keys import HybridPrivateKey
from app.capabilities.encryption.protocol import CURRENT_PROFILE
from app.integrations.kms import KMS
from app.models.schema.recovery import LinkageKey, NewSurveyKey, RecoveryKey
from app.models.schema.types import SurveyId, SurveyKeyVersionId

LINKAGE_PURPOSE = "flowform:survey-linkage-private-key"


class SurveyKeys:
    def __init__(self, kms: KMS, environment: str, encryption_key: str | None, linkage_key: str | None) -> None:
        self.kms, self.environment = kms, environment
        self.encryption_key, self.linkage_key = encryption_key, linkage_key

    def context(self, survey_id: int, version: int, protocol: int, purpose: str = "flowform:survey-private-key") -> dict[str, str]:
        return {
            "environment": self.environment,
            "purpose": purpose,
            "survey": str(survey_id),
            "key_version": str(version),
            "protocol": str(protocol),
        }

    async def create(self, survey_id: SurveyId, version: SurveyKeyVersionId) -> NewSurveyKey:
        if self.encryption_key is None or self.linkage_key is None:
            raise SubmissionUnavailable
        # Two independent hybrid pairs, each private key under its own KMS key.
        private, linkage = HybridPrivateKey.generate(), HybridPrivateKey.generate()
        protocol = CURRENT_PROFILE.version
        encryption_context = self.context(survey_id, version, protocol)
        protected_private, encryption_arn = await self.kms.encrypt(self.encryption_key, private.private_bytes(), encryption_context)
        protected_linkage, linkage_arn = await self.kms.encrypt(
            self.linkage_key, linkage.private_bytes(), self.context(survey_id, version, protocol, LINKAGE_PURPOSE)
        )
        return NewSurveyKey(
            survey_id=survey_id,
            version=version,
            protocol_version=protocol,
            public_key=private.public_bytes(),
            wrapped_private_key=protected_private,
            linkage_public_key=linkage.public_bytes(),
            wrapped_linkage_private_key=protected_linkage,
            encryption_kms_key_arn=encryption_arn,
            linkage_kms_key_arn=linkage_arn,
        )

    async def linkage(self, key: LinkageKey) -> HybridPrivateKey:
        """SK_link, for recovery and cleanup only."""
        plaintext = await self.kms.decrypt(
            key.linkage_kms_key_arn,
            key.wrapped_linkage_private_key,
            self.context(key.survey_id, key.version, key.protocol_version, LINKAGE_PURPOSE),
        )
        return HybridPrivateKey.from_private_bytes(plaintext)

    async def private(self, key: RecoveryKey) -> HybridPrivateKey:
        plaintext = await self.kms.decrypt(
            key.encryption_kms_key_arn, key.wrapped_private_key, self.context(key.survey_id, key.version, key.protocol_version)
        )
        return HybridPrivateKey.from_private_bytes(plaintext)
