import msgspec

from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision


class StoredResponse(msgspec.Struct, frozen=True):
    response_locator: ResponseLocator
    protocol_version: ProtocolVersion
    revision: SnapshotRevision
    encrypted_payload: bytes
