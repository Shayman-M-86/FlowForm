"""FAKE feature service: an instance holding shared dependencies.

TODO(fake-encryption-demo): TEMPORARY AND FAKE. Delete with the rest of the
demo (grep "fake-encryption-demo").

One instance is built in ``create_app`` and shared by every request, so it
holds only long-lived, concurrency-safe dependencies. Request-scoped things
(a database session, the acting user) would be method parameters instead.
"""

from app.api.services import FeatureService
from app.capabilities.fake_encryption.encryption import FakeEncryption
from app.features.fake_encryption.schemas import FakeDecrypted, FakeEncrypted


class FakeEncryptionService(FeatureService):
    dependency_key = "fake_encryption_service"

    def __init__(self, encryption: FakeEncryption) -> None:
        self.encryption = encryption

    def encrypt(self, plaintext: str) -> FakeEncrypted:
        return FakeEncrypted(
            ciphertext=self.encryption.encrypt(plaintext),
            key_id=self.encryption.key_id,
            fingerprint=self.encryption.fingerprint(plaintext),
        )

    def decrypt(self, ciphertext: str) -> FakeDecrypted:
        plaintext = self.encryption.decrypt(ciphertext)
        return FakeDecrypted(plaintext=plaintext, fingerprint=self.encryption.fingerprint(plaintext))
