"""A verifier, local validation/encryption and one conditional response write."""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.encryption.snapshots import encrypt_snapshot
from app.capabilities.encryption.tokens import SubmissionVerifier, decode_binary
from app.features.submission_snapshots import repository
from app.features.submission_snapshots.errors import InvalidSnapshotError, StaleSnapshotError
from app.features.submission_snapshots.schemas import SavedSnapshot, SaveSnapshotRequest
from app.models.schema.survey_document.validation.submissions import SubmissionSnapshot, revision_value
from app.models.schema.survey_document.validation.validator import validate_snapshot
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision


class SnapshotService(FeatureService):
    dependency_key = "snapshot_service"

    def __init__(self, verifier: SubmissionVerifier) -> None:
        self.verifier = verifier

    async def save(self, session: AsyncSession, data: SaveSnapshotRequest) -> SavedSnapshot:
        async with asyncio.timeout(30):
            claims = self.verifier.verify(data.submission_token)
            snapshot = SubmissionSnapshot(answers=data.answers)
            revision = SnapshotRevision(revision_value(data.revision))
            protocol = ProtocolVersion(claims.protocol_version)
            locator = ResponseLocator(decode_binary(claims.response_locator, 32))
            try:
                validate_snapshot(snapshot, claims.answer_definitions)
                payload = encrypt_snapshot(
                    snapshot, decode_binary(claims.session_public_key, 1216), protocol, claims.store_namespace, locator, revision
                )
            except ValueError as error:
                raise InvalidSnapshotError from error
            async with session.begin():
                accepted = await repository.upsert(session, locator, protocol, revision, payload)
                if accepted is None:
                    raise StaleSnapshotError
            return SavedSnapshot(revision=str(accepted))
