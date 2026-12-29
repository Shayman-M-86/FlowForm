"""Create new signing material in a new private directory; never rotate or overwrite."""

import argparse
import json
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import TypeAdapter, ValidationError

from app.core.settings import Name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--key-id", required=True)
    args = parser.parse_args()
    try:
        TypeAdapter(Name).validate_python(args.key_id)
    except ValidationError:
        parser.error("key-id must be 1..64 letters, digits, underscores or hyphens")
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    values = {
        "FLOWFORM_PERMISSION_SIGNING_SECRET": secrets.token_urlsafe(48),
        "FLOWFORM_SUBMISSION_SIGNING_PRIVATE_KEY": private,
        "FLOWFORM_SUBMISSION_VERIFICATION_KEYS": json.dumps({args.key_id: public}),
        "FLOWFORM_SUBMISSION_SIGNING_KEY_ID": args.key_id,
    }
    args.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, value in values.items():
        with os.fdopen(os.open(args.directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
            output.write(value)
    print(f"Created new signing material in {args.directory}. Existing deployments were not modified.")


if __name__ == "__main__":
    main()
