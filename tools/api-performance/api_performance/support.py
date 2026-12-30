"""Shared benchmark inputs and measurement conventions."""

import json
import math
import os
from contextlib import asynccontextmanager
from statistics import mean, median

from app.core.settings import Settings
from app.integrations.kms import KMS
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(values),
        "mean_ms": mean(values),
        "median_ms": median(values),
        **{f"p{p}_ms": ordered[math.ceil(len(values) * p / 100) - 1] for p in (95, 99)},
        "min_ms": ordered[0],
        "max_ms": ordered[-1],
    }


class LocalKMS(KMS):
    def __init__(self, root):
        super().__init__("test", enabled=False)
        self.root = AESGCM(bytes.fromhex(root))

    @asynccontextmanager
    async def connected(self):
        yield self

    async def encrypt(self, key_id, plaintext, context):
        nonce = os.urandom(12)
        return nonce + self.root.encrypt(nonce, plaintext, json.dumps(context, sort_keys=True).encode()), key_id

    async def decrypt(self, key_arn, ciphertext, context):
        return self.root.decrypt(ciphertext[:12], ciphertext[12:], json.dumps(context, sort_keys=True).encode())


def settings(runtime, core, response, cache_name):
    private = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(runtime["signing"]))
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    return Settings(
        _env_file=None,
        flowform={
            "env": "test",
            "auth0": {"domain": "benchmark.invalid", "audience": "benchmark"},
            "server": {"site_url": "https://benchmark.invalid"},
            "permission": {"signing_secret": runtime["secret"]},
            "encryption": {"kms_key_arn": "benchmark-encryption", "linkage_kms_key_arn": "benchmark-linkage"},
            "submission": {"signing_private_key": pem, "environment": "comparison"},
            "cache": {"name": cache_name, "capacity": 1000},
            "logging": {"level": "WARNING"},
            "tracing": {"enabled": False},
        },
        database={"core": {"url": core}, "response": {"url": response}},
    )


def survey_data(field_count: int, survey: str) -> tuple[dict, list[dict]]:
    blocks, answers = [], []
    for index in range(field_count):
        key = index + 1
        if survey == "text" or index % 3 == 0:
            interaction, spec, value = {"kind": "short_text"}, {"type": "string", "required": True}, "A" * 64
        elif index % 3 == 1:
            interaction, spec, value = {"kind": "number"}, {"type": "integer", "required": True, "min": 0, "max": 100}, 42
        else:
            interaction = {"kind": "multiple_choice", "options": [{"id": "a", "key": 0, "label": "Option A"}]}
            spec, value = {"type": "choice_set", "required": True}, [0]
        blocks.append(
            {
                "id": f"block-{index}",
                "type": "input",
                "field": {"id": f"field-{index}", "key": key, "prompt": "Question", "interaction": interaction, "answerSpec": spec},
            }
        )
        answers.append({"type": spec["type"], "field_key": key, "state": "answered", "answer_value": value})
    return {"title": "Latency survey", "sections": [{"id": "main", "title": "Questions", "blocks": blocks}]}, answers
