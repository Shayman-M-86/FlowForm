"""TODO(fake-encryption-demo): TEMPORARY AND FAKE request/response shapes."""

from pydantic import BaseModel


class FakeEncryptRequest(BaseModel):
    plaintext: str


class FakeEncrypted(BaseModel):
    ciphertext: str
    key_id: str
    fingerprint: str


class FakeDecryptRequest(BaseModel):
    ciphertext: str


class FakeDecrypted(BaseModel):
    plaintext: str
    fingerprint: str
