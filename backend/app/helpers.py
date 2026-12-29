"""Small helpers with no home of their own."""

import base64
from hashlib import sha256


def encode_base64url(value: bytes) -> str:
    """Unpadded base64url, as JWT claims and invitation pages carry binary."""
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def decode_base64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def require[T](value: T | None, error: type[Exception] | Exception) -> T:
    if value is None:
        raise error
    return value


def token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()
