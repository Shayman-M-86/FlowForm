"""Start executes a signed identity plan in one atomic write; saves remain independent."""

import time
from datetime import UTC, datetime
from secrets import token_urlsafe
from typing import cast
from uuid import uuid4

from flowform_cache import SurveyPublicKeyCache
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.encryption.errors import MalformedKeyMaterialError
from app.capabilities.encryption.material import generate_material
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.tokens import SubmissionIssuer
from app.capabilities.survey_access.errors import SurveyAccessAccountError
from app.capabilities.survey_access.tokens import SurveyAccess
from app.features.respondent.errors import (
    SessionExpiredError,
    SessionNotFoundError,
    SessionStateError,
    SnapshotRevisionError,
    SurveyUnavailableError,
)
from app.features.respondent.repositories import sessions as repository
from app.features.respondent.schemas import (
    CompleteSessionRequest,
    CompleteSessionResponse,
    StartSessionRequest,
    StartSessionResponse,
)
from app.features.respondent.services.identity import token_hash
from app.helpers import decode_base64url
from app.models.orm import SubmissionSession
from app.models.schema.types import ProtocolVersion, SubmissionSessionId, Timestamp, UserId
from app.repositories import responses


def already_completed(record: SubmissionSession, revision: int) -> bool:
    """Whether this completion already happened, so it is answered again.
    Raises when the session cannot complete at this revision now."""
    if record.session_status == "completed":
        if record.completion_revision != revision:
            raise SnapshotRevisionError
        return True

    if record.expires_at <= datetime.now(UTC):
        raise SessionExpiredError

    if record.session_status != "in_progress":
        raise SessionStateError

    return False


class SessionService(FeatureService):
    dependency_key = "submission_session_service"

    def __init__(self, access: SurveyAccess, issuer: SubmissionIssuer, recovery: ResponseRecovery) -> None:
        self.access = access
        self.issuer = issuer
        self.recovery = recovery
        self.namespace = recovery.namespace
        self.environment = recovery.keys.environment

    # flowcheck: ignore[FF-C-004] protected material, issued credentials, session insertion and single-use consumption share one transaction
    async def start(
        self, session: AsyncSession, user_id: UserId | None, cache: SurveyPublicKeyCache, data: StartSessionRequest
    ) -> tuple[StartSessionResponse, str | None]:
        access = self.access.verify(data.access_token)
        if access.user_id is not None and access.user_id != user_id:
            raise SurveyAccessAccountError
        self.issuer.require_enabled()

        async with session.begin():
            digest = decode_base64url(access.public_keys_digest)
            keys = cache.get(access.survey_id, access.key_version, expected_digest=digest)
            if keys is None:
                key = await repository.get_public_keys(session, access.survey_id, access.key_version)
                if key is None:
                    raise SurveyUnavailableError
                if cache.insert(key.survey_id, key.version, key.protocol_version, key.public_key, key.linkage_public_key) != digest:
                    raise MalformedKeyMaterialError("stored survey public keys differ from those resolution signed")
                keys = (key.protocol_version, key.public_key, key.linkage_public_key)
            protocol = ProtocolVersion(keys[0])

            session_id = SubmissionSessionId(uuid4())
            issued_at = int(time.time())
            started_at = datetime.fromtimestamp(issued_at, UTC)
            expires_at = datetime.fromtimestamp(issued_at + self.issuer.lifetime, UTC)

            material = generate_material(self.environment, access.survey_id, access.key_version, session_id, keys)
            token = self.issuer.issue(material.public_key, material.locator, self.namespace, protocol, access.answer_definitions, issued_at)

            completion_token = token_urlsafe(32)
            recognition = token_urlsafe(32) if access.identity.rotate_recognition else None
            record = SubmissionSession(
                project_id=access.project_id,
                survey_id=access.survey_id,
                survey_version_id=access.version_id,
                response_store_id=access.response_store_id,
                key_version=access.key_version,
                protocol_version=protocol,
                session_public_key=material.public_key,
                protected_private_key=material.protected_private_key,
                protected_response_locator=material.protected_locator,
                project_subject_id=access.subject_id,
                link_id=access.link_id,
                store_namespace=self.namespace,
                completion_token_hash=token_hash(completion_token),
                expires_at=expires_at,
            )
            record.id, record.started_at = session_id, started_at
            await repository.create_session(session, access, record, token_hash(recognition) if recognition is not None else None)

        return StartSessionResponse(
            started_at=started_at,
            expires_at=expires_at,
            subject_code=access.identity.subject_code,
            submission_token=token,
            completion_token=completion_token,
        ), recognition

    async def complete(
        self,
        session: AsyncSession,
        response_session: AsyncSession,
        data: CompleteSessionRequest,
    ) -> CompleteSessionResponse:
        async with session.begin():
            locked = await repository.lock_completion(session, token_hash(data.completion_token))
            if locked is None:
                raise SessionNotFoundError
            record, key = locked.SubmissionSession, locked.SurveyKeyVersion

            revision = int(data.revision)
            if already_completed(record, revision):
                return CompleteSessionResponse(
                    completed_at=cast(Timestamp, record.completed_at),
                    revision=data.revision,
                )

            locator = await self.recovery.locator(record, key)

            async with response_session.begin():
                stored = await responses.revision(response_session, locator)

            if stored != (record.protocol_version, revision):
                raise SnapshotRevisionError

            completed_at = max(datetime.now(UTC), record.started_at)

            await repository.mark_completed(
                session,
                record.id,
                revision,
                completed_at,
            )

            return CompleteSessionResponse(
                completed_at=completed_at,
                revision=data.revision,
            )
