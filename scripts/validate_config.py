"""Validate configuration without starting clients, opening databases, or exposing values."""

import argparse
import json
from pathlib import Path

from pydantic import ValidationError

from app.capabilities.encryption.tokens import SubmissionIssuer, verification_keys
from app.core import settings as settings_module
from app.core.settings import DatabaseCommandSettings, Settings
from app.core.submission_cleanup import CleanupSettings
from app.database.config import connection_tls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("api", "database", "cleanup"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--secrets-dir", type=Path, help="Use this mounted/generated secret directory for this validation process.")
    parser.add_argument(
        "--require-submissions", action="store_true", help="Require usable signing keys, paired KMS keys and an explicit deployed environment."
    )
    args = parser.parse_args()
    if args.require_submissions and args.profile != "api":
        parser.error("--require-submissions applies to the api profile")
    model = {"api": Settings, "database": DatabaseCommandSettings, "cleanup": CleanupSettings}[args.profile]
    if args.secrets_dir is not None:
        settings_module.SECRETS_DIRECTORY = args.secrets_dir
    try:
        settings = model(_env_file=args.env_file)
    except ValidationError as error:
        print(json.dumps(error.errors(include_input=False, include_context=False, include_url=False)))
        return 1
    try:
        databases = (
            settings.database.values() if isinstance(settings, DatabaseCommandSettings) else (settings.database.core, settings.database.response)
        )
        for database in databases:
            if database.url.get_secret_value().scheme == "postgresql+asyncpg":
                connection_tls(database)
        if isinstance(settings, Settings):
            submission = settings.flowform.submission
            signer = SubmissionIssuer(
                submission.signing_private_key.get_secret_value() if submission.signing_private_key else None,
                submission.signing_key_id,
                submission.issuer,
                submission.audience,
                submission.lifetime_seconds,
            )
            verification_keys(submission.verification_keys, signer)
            if args.require_submissions:
                if signer.private_key is None or settings.flowform.encryption.kms_key_arn is None:
                    print("Submission issuance requires a signing private key and both KMS keys.")
                    return 1
                if settings.flowform.env in ("staging", "prod") and submission.environment == "development":
                    print("Set an explicit FLOWFORM_SUBMISSION_ENVIRONMENT for the deployed database.")
                    return 1
    except ValueError, OSError:
        print("Invalid submission signing/verification material or unreadable TLS CA configuration; values were not printed.")
        return 1
    print(f"{args.profile} configuration is valid; no services were contacted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
