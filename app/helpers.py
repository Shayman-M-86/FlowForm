"""Small helpers with no home of their own."""

import base64


def encode_base64url(value: bytes) -> str:
    """Unpadded base64url, as JWT claims and invitation pages carry binary."""
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def decode_base64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
