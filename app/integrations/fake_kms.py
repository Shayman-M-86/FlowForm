"""FAKE external key service for the fake encryption demo.

TODO(fake-encryption-demo): TEMPORARY AND FAKE. Delete with the rest of the
demo (grep "fake-encryption-demo"). This is not a KMS client: it talks to no
provider and hands out a hard-coded key. It exists only to show an
integration being constructed once in ``create_app`` and passed down.
"""


class FakeKMSClient:
    """Stands in for a long-lived provider client (e.g. an AWS KMS client)."""

    def __init__(self, key_id: str) -> None:
        self.key_id = key_id
        self._key = b"not-a-real-key-do-not-use"  # FAKE: hard-coded, never secret

    def data_key(self) -> bytes:
        return self._key
