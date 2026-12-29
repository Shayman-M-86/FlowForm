import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FIELDS = int(os.environ.get("FLOWFORM_PERF_FIELDS", "50"))
RUNTIME = json.loads(Path("/results/runtime.json").read_text())


class Wrapping:
    def __init__(self):
        self.aes = AESGCM(bytes.fromhex(RUNTIME["root"]))

    def encrypt(self, KeyId, Plaintext, EncryptionContext):
        nonce = os.urandom(12)
        data = nonce + self.aes.encrypt(nonce, Plaintext, json.dumps(EncryptionContext, sort_keys=True).encode())
        return {"CiphertextBlob": data, "KeyId": KeyId}

    def decrypt(self, KeyId, CiphertextBlob, EncryptionContext):
        data = self.aes.decrypt(CiphertextBlob[:12], CiphertextBlob[12:], json.dumps(EncryptionContext, sort_keys=True).encode())
        return {"Plaintext": data, "KeyId": KeyId}


def survey_data():
    blocks, answers = [], []
    for i in range(FIELDS):
        blocks.append(
            {
                "id": f"block-{i}",
                "type": "input",
                "field": {
                    "id": f"field-{i}",
                    "key": i + 1,
                    "prompt": "Question",
                    "interaction": {"kind": "short_text"},
                    "answerSpec": {"type": "string", "required": True},
                },
            }
        )
        answers.append({"type": "string", "field_key": i + 1, "state": "answered", "answer_value": "A" * 64})
    return {"title": "Comparison survey", "sections": [{"id": "main", "title": "Questions", "blocks": blocks}]}, answers
