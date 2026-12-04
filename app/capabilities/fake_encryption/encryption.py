"""FAKE encryption capability: one instance, built from an integration.

TODO(fake-encryption-demo): TEMPORARY AND FAKE. Delete with the rest of the
demo (grep "fake-encryption-demo"). XOR with a fixed key is NOT encryption,
and a truncated hash is not a secure fingerprint.
"""

import base64
from hashlib import sha256
from itertools import cycle

from app.integrations.fake_kms import FakeKMSClient


class FakeEncryption:
    """Receives its integration through the constructor and keeps it."""

    def __init__(self, kms: FakeKMSClient) -> None:
        self.kms = kms

    @property
    def key_id(self) -> str:
        return self.kms.key_id

    def encrypt(self, plaintext: str) -> str:
        return base64.b64encode(self._xor(plaintext.encode())).decode()

    def decrypt(self, ciphertext: str) -> str:
        return self._xor(base64.b64decode(ciphertext)).decode()

    def fingerprint(self, text: str) -> str:
        return sha256(text.encode()).hexdigest()[:12]

    def _xor(self, data: bytes) -> bytes:
        return bytes(b ^ k for b, k in zip(data, cycle(self.kms.data_key()), strict=False))
