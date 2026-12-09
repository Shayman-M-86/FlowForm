"""A reused async KMS client; immutable key ARNs are returned with ciphertext.

No application data access. Contexts contain identifiers and purposes, never
personal data or secrets. Construction does no network I/O.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session
from botocore.exceptions import BotoCoreError, ClientError

from app.core.errors import ApplicationError, UnavailableError

if TYPE_CHECKING:
    from types_aiobotocore_kms import KMSClient


class KMSUnavailableError(UnavailableError):
    detail = "The encryption key service is unavailable."


class KMSDecryptionError(ApplicationError):
    detail = "Protected encryption material could not be recovered."


class KMS:
    def __init__(self, region: str, enabled: bool) -> None:
        self.region, self.enabled = region, enabled
        self.client: KMSClient | None = None

    @asynccontextmanager
    async def connected(self) -> AsyncGenerator[Self]:
        if not self.enabled:
            yield self
            return
        config = AioConfig(connect_timeout=5, read_timeout=10, retries={"mode": "standard", "total_max_attempts": 3})
        async with get_session().create_client("kms", region_name=self.region, config=config) as client:
            self.client = client
            try:
                yield self
            finally:
                self.client = None

    def require_client(self) -> KMSClient:
        if self.client is None:
            raise KMSUnavailableError
        return self.client

    async def encrypt(self, key_id: str, plaintext: bytes, context: dict[str, str]) -> tuple[bytes, str]:
        try:
            result = await self.require_client().encrypt(
                KeyId=key_id, Plaintext=plaintext, EncryptionContext=context, EncryptionAlgorithm="SYMMETRIC_DEFAULT"
            )
        except (BotoCoreError, ClientError) as error:
            raise KMSUnavailableError("KMS encrypt failed") from error
        return result["CiphertextBlob"], result["KeyId"]

    async def decrypt(self, key_arn: str, ciphertext: bytes, context: dict[str, str]) -> bytes:
        client = self.require_client()
        try:
            result = await client.decrypt(
                KeyId=key_arn, CiphertextBlob=ciphertext, EncryptionContext=context, EncryptionAlgorithm="SYMMETRIC_DEFAULT"
            )
        except client.exceptions.InvalidCiphertextException as error:
            raise KMSDecryptionError from error
        except (BotoCoreError, ClientError) as error:
            raise KMSUnavailableError("KMS decrypt failed") from error
        return result["Plaintext"]
