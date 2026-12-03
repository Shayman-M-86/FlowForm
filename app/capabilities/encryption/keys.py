"""Hybrid key representation, ``key_representation`` 1: docs/architecture/encryption-architecture-idea/04-encryption-protocol.md.

FlowForm-specific serialisation, not the standard X-Wing private key encoding.
X-Wing defines a private key as one 32-byte seed from which both component keys
are expanded; ``cryptography`` builds the hybrid key from two separately
generated component keys instead. Storing both component seeds avoids writing
that expansion ourselves, at a cost of 64 bytes per key.

Private key, 96 bytes: ML-KEM-768 seed ``d || z`` (64, FIPS 203) followed by the
X25519 private scalar (32, RFC 7748).

Public key, 1,216 bytes: ML-KEM-768 encapsulation key (1,184) followed by the
X25519 public key (32), the same component order as X-Wing.

Both survey and session keys use this representation. It is part of draft
profile 1 and is not durable until that profile is marked final.
"""

from dataclasses import dataclass
from typing import Final, Self

from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import mlkem, x25519

from app.capabilities.encryption.errors import MalformedKeyMaterialError

MLKEM768_SEED_LENGTH: Final = 64
MLKEM768_PUBLIC_KEY_LENGTH: Final = 1184
X25519_KEY_LENGTH: Final = 32
PRIVATE_KEY_LENGTH: Final = MLKEM768_SEED_LENGTH + X25519_KEY_LENGTH
PUBLIC_KEY_LENGTH: Final = MLKEM768_PUBLIC_KEY_LENGTH + X25519_KEY_LENGTH


@dataclass(frozen=True, slots=True)
class HybridPrivateKey:
    """An ML-KEM-768 + X25519 private key, kept as its components so it can be serialised.

    The library's combined HPKE key object does not expose its components, so
    this holds them and builds the combined key on demand.
    """

    mlkem_key: mlkem.MLKEM768PrivateKey
    x25519_key: x25519.X25519PrivateKey

    @classmethod
    def generate(cls) -> Self:
        """Generate both components independently from the OS CSPRNG."""
        return cls(mlkem.MLKEM768PrivateKey.generate(), x25519.X25519PrivateKey.generate())

    @classmethod
    def from_private_bytes(cls, data: bytes) -> Self:
        """Rebuild both components from the 96-byte FlowForm representation."""
        if len(data) != PRIVATE_KEY_LENGTH:
            raise MalformedKeyMaterialError(f"hybrid private key is {len(data)} bytes, expected {PRIVATE_KEY_LENGTH}")
        try:
            return cls(
                mlkem.MLKEM768PrivateKey.from_seed_bytes(data[:MLKEM768_SEED_LENGTH]),
                x25519.X25519PrivateKey.from_private_bytes(data[MLKEM768_SEED_LENGTH:]),
            )
        except ValueError as error:
            raise MalformedKeyMaterialError("hybrid private key component rejected") from error

    def private_bytes(self) -> bytes:  # flowcheck: ignore[FF-R8-001] scaffold; issuance and recovery code will call it
        """The 96-byte FlowForm representation. Secret: protect it before it leaves memory."""
        return self.mlkem_key.private_bytes_raw() + self.x25519_key.private_bytes_raw()

    def public_bytes(self) -> bytes:  # flowcheck: ignore[FF-R8-001] scaffold; issuance and recovery code will call it
        """The 1,216-byte public key, derived from the components."""
        return self.mlkem_key.public_key().public_bytes_raw() + self.x25519_key.public_key().public_bytes_raw()

    def hpke_private_key(self) -> hpke.MLKEM768X25519PrivateKey:  # flowcheck: ignore[FF-R8-001] scaffold; issuance and recovery code will call it
        """The combined key the HPKE suite decrypts with."""
        return hpke.MLKEM768X25519PrivateKey(self.mlkem_key, self.x25519_key)


def load_public_key(data: bytes) -> hpke.MLKEM768X25519PublicKey:  # flowcheck: ignore[FF-R8-001] scaffold; issuance and recovery code will call it
    """Rebuild the combined HPKE public key from its 1,216-byte representation.

    The library rejects a malformed ML-KEM encoding here; a low-order X25519
    point loads but HPKE encryption refuses it.
    """
    if len(data) != PUBLIC_KEY_LENGTH:
        raise MalformedKeyMaterialError(f"hybrid public key is {len(data)} bytes, expected {PUBLIC_KEY_LENGTH}")
    try:
        return hpke.MLKEM768X25519PublicKey(
            mlkem.MLKEM768PublicKey.from_public_bytes(data[:MLKEM768_PUBLIC_KEY_LENGTH]),
            x25519.X25519PublicKey.from_public_bytes(data[MLKEM768_PUBLIC_KEY_LENGTH:]),
        )
    except ValueError as error:
        raise MalformedKeyMaterialError("hybrid public key component rejected") from error
