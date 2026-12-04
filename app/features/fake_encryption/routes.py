"""FAKE encryption endpoints: a route receiving an injected service instance.

TODO(fake-encryption-demo): TEMPORARY AND FAKE. Delete with the rest of the
demo (grep "fake-encryption-demo"). Hidden from OpenAPI; signed-in users only.

``fake_encryption_service: NamedDependency[FakeEncryptionService]`` is resolved by name from the
``dependencies`` registered in ``create_app``: Litestar hands every request the
same instance. Handlers call its methods and nothing else.
"""

from litestar import Router, post
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import require_user
from app.features.fake_encryption.schemas import FakeDecrypted, FakeDecryptRequest, FakeEncrypted, FakeEncryptRequest
from app.features.fake_encryption.service import FakeEncryptionService


@post("/encrypt", status_code=200, sync_to_thread=False)
def fake_encrypt(data: JSONBody[FakeEncryptRequest], fake_encryption_service: NamedDependency[FakeEncryptionService]) -> FakeEncrypted:
    return fake_encryption_service.encrypt(data.plaintext)


@post("/decrypt", status_code=200, sync_to_thread=False)
def fake_decrypt(data: JSONBody[FakeDecryptRequest], fake_encryption_service: NamedDependency[FakeEncryptionService]) -> FakeDecrypted:
    return fake_encryption_service.decrypt(data.ciphertext)


router = Router(
    path="/fake-encryption",
    route_handlers=[fake_encrypt, fake_decrypt],
    guards=[require_user],
    include_in_schema=False,
    tags=["Fake encryption (temporary)"],
)
