"""Translate a FlowForm backend.env file; never deploy or print secret values."""

import argparse
import json
import os
from pathlib import Path

from dotenv import dotenv_values

RENAMED = {
    "FLOWFORM_TRACING_OTLP_ENDPOINT": "OTEL_EXPORTER_OTLP_ENDPOINT",
    "FLOWFORM_TRACING_SAMPLE_RATIO": "OTEL_TRACES_SAMPLER_ARG",
    "FLOWFORM_TRACING_SERVICE_NAME": "OTEL_SERVICE_NAME",
}
OBSOLETE = {
    "FLOWFORM_APP_SECRET_KEY",
    "FLOWFORM_APP_SECRET_KEY_FILE",
    "FLOWFORM_AUTH0_CLIENT_ID",
    "FLOWFORM_AUTH0_MGMT_VALIDATE_ON_STARTUP",
    "FLOWFORM_CORS_SUPPORTS_CREDENTIALS",
    "FLOWFORM_ENCRYPTION_LINKAGE_SECRET_ARN",
}


def translate(values: dict[str, str]) -> dict[str, str]:
    if values.get("FLOWFORM_ENCRYPTION_LINKAGE_SECRET_ARN") and not values.get("FLOWFORM_ENCRYPTION_LINKAGE_KMS_KEY_ARN"):
        raise ValueError("The legacy linkage secret is not a KMS key; supply FLOWFORM_ENCRYPTION_LINKAGE_KMS_KEY_ARN")
    translated = {key: value for key, value in values.items() if key not in OBSOLETE and key not in RENAMED}
    for old, new in RENAMED.items():
        if old in values:
            translated.setdefault(new, values[old])
    if "OTEL_TRACES_SAMPLER_ARG" in translated:
        translated.setdefault("OTEL_TRACES_SAMPLER", "parentbased_traceidratio")
    if translated.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").startswith("http://"):
        translated.setdefault("OTEL_EXPORTER_OTLP_INSECURE", "true")
    return translated


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.input.is_file():
        parser.error("The input environment file does not exist")
    if args.input.resolve() == args.output.resolve():
        parser.error("Use a separate output file so the original configuration remains reviewable")
    values = {key: value for key, value in dotenv_values(args.input, interpolate=False).items() if value is not None}
    try:
        translated = translate(values)
    except ValueError as error:
        parser.error(str(error))
    # Outputs may contain credentials inherited from the input: always private.
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as output:
        os.fchmod(output.fileno(), 0o600)
        output.write("".join(f"{key}={json.dumps(value)}\n" for key, value in sorted(translated.items())))
    print(f"Wrote translated configuration to {args.output}; removed legacy settings: {', '.join(sorted(OBSOLETE & values.keys())) or 'none'}")


if __name__ == "__main__":
    main()
