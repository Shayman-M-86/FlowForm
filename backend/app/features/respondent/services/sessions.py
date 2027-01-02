"""Start executes a verified access grant in one atomic write; saves remain independent."""

import time
from datetime import UTC, datetime
from secrets import token_urlsafe
from typing import cast
from uuid import uuid4

from asyncpg import Connection
from flowform_cache import SurveyPublicKeyCache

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
from app.helpers import decode_base64url, require, token_hash
from app.integrations.live import LiveUpdates, answer_topic, survey_topic
from app.models.schema.session_completion import Completion
from app.models.schema.types import ProtocolVersion, SubmissionSessionId, Timestamp, UserId
from app.repositories import responses


def already_completed(record: Completion, revision: int) -> bool:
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

    def __init__(self, access: SurveyAccess, issuer: SubmissionIssuer, recovery: ResponseRecovery, live: LiveUpdates | None = None) -> None:
        self.live = live
        self.access = access
        self.issuer = issuer
        self.recovery = recovery
        self.namespace = recovery.namespace
        self.environment = recovery.keys.environment

    # flowcheck: ignore[FF-C-004] protected material, issued credentials, subject and session insertion share one transaction
    async def start(self, conn: Connection, user_id: UserId | None, cache: SurveyPublicKeyCache, data: StartSessionRequest) -> StartSessionResponse:
        access = self.access.verify(data.access_token)
        if access.user_id is not None and access.user_id != user_id:
            raise SurveyAccessAccountError
        self.issuer.require_enabled()

        async with conn.transaction():
            digest = decode_base64url(access.public_keys_digest)
            keys = cache.get(access.survey_id, access.key_version, expected_digest=digest)
            if keys is None:
                key = require(await repository.get_public_keys(conn, access.survey_id, access.key_version), SurveyUnavailableError)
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
            record = repository.NewSession(
                id=session_id,
                started_at=started_at,
                protocol_version=protocol,
                session_public_key=material.public_key,
                protected_private_key=material.protected_private_key,
                protected_response_locator=material.protected_locator,
                store_namespace=self.namespace,
                completion_token_hash=token_hash(completion_token),
                expires_at=expires_at,
            )
            subject_code = await repository.create_session(conn, access, record)

        if self.live:
            self.live.publish(survey_topic(access.survey_id), type="started")
        return StartSessionResponse(
            started_at=started_at,
            expires_at=expires_at,
            subject_code=subject_code,
            submission_token=token,
            completion_token=completion_token,
        )

    async def complete(
        self,
        conn: Connection,
        response_conn: Connection,
        data: CompleteSessionRequest,
    ) -> CompleteSessionResponse:
        digest = token_hash(data.completion_token)
        record = require(await repository.get_completion(conn, digest), SessionNotFoundError)
        revision = int(data.revision)
        if already_completed(record, revision):
            return CompleteSessionResponse(completed_at=cast(Timestamp, record.completed_at), revision=data.revision)

        locator = await self.recovery.locator(record, record.linkage_key)
        stored = await responses.revision(response_conn, locator)
        if stored == (record.protocol_version, revision):
            completed_at = max(datetime.now(UTC), record.started_at)
            if await repository.mark_completed(conn, record, revision, completed_at):
                if self.live:
                    self.live.publish(survey_topic(record.survey_id), type="completed")
                    self.live.publish(answer_topic(locator), type="completed", revision=data.revision, completed_at=completed_at)
                return CompleteSessionResponse(completed_at=completed_at, revision=data.revision)

        # A competing request may have completed this revision while we read the snapshot.
        current = require(await repository.get_completion(conn, digest), SessionNotFoundError)
        if already_completed(current, revision):
            return CompleteSessionResponse(completed_at=cast(Timestamp, current.completed_at), revision=data.revision)
        raise SnapshotRevisionError
