"""Core-owned issuance and completion. Saves never call this service."""

import time
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_urlsafe
from typing import cast
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.encryption.material import generate_material
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.encryption.tokens import SubmissionIssuer, SubmissionUnavailable
from app.capabilities.encryption.validation import compile_definitions
from app.capabilities.respondents import repository as respondents
from app.capabilities.respondents.errors import LinkAlreadyUsedError, LinkNotFoundError, SurveyNoResponseStoreError
from app.capabilities.respondents.service import resolve_subject, validate_entry
from app.features.submission_sessions import repository
from app.features.submission_sessions.errors import (
    SessionExpiredError,
    SessionNotFoundError,
    SessionStateError,
    SnapshotRevisionError,
)
from app.features.submission_sessions.schemas import CompleteSessionRequest, CompleteSessionResponse, StartSessionRequest, StartSessionResponse
from app.models.orm import SubmissionSession, Survey, SurveyLink, SurveyVersion
from app.models.schema.types import ResponseStoreId, SubmissionSessionId, Timestamp, UserId
from app.repositories import responses


async def resolve_entry(session: AsyncSession, user_id: UserId | None, data: StartSessionRequest) -> tuple[Survey, SurveyVersion, SurveyLink | None]:
    """The survey, its published version and the link, read without locks. An
    assigned link is claimed by the conditional write in consume_link."""
    access = data.access
    if access.type == "link_token":
        row = await respondents.get_resolution(session, access.token)
        if row is None:
            raise LinkNotFoundError
        link = row.SurveyLink
        version = validate_entry(row.Survey, row.SurveyVersion, link, user_id, row.assigned_user_id)
        if link.assigned_subject_id is not None and await repository.consume_link(session, link.id) is None:
            raise LinkAlreadyUsedError
        return row.Survey, version, link
    row = await respondents.public_resolution(session, access.public_slug)
    if row is None:
        raise LinkNotFoundError
    return row.Survey, validate_entry(row.Survey, row.SurveyVersion, None, user_id, None), None


class SessionService(FeatureService):
    dependency_key = "submission_session_service"

    def __init__(self, keys: SurveyKeys, issuer: SubmissionIssuer, recovery: ResponseRecovery) -> None:
        self.keys, self.issuer, self.recovery = keys, issuer, recovery
        self.namespace = recovery.namespace

    async def start(
        self, session: AsyncSession, user_id: UserId | None, data: StartSessionRequest, recognition_token: str | None
    ) -> tuple[StartSessionResponse, str | None]:
        self.issuer.require_enabled()
        async with session.begin():
            survey, version, link = await resolve_entry(session, user_id, data)
            store = await repository.get_store(session, cast(ResponseStoreId, survey.default_response_store_id), survey.project_id)
            if store is None:
                raise SurveyNoResponseStoreError
            if store.connection_reference != {"bind_key": "response"}:
                raise SubmissionUnavailable("The response destination is not configured on this deployment")
            definitions = compile_definitions(cast(dict, version.content))
            key = await repository.active_key(session, survey.id)
            if key is None:
                # A session starting at the same moment may insert the first key; then read that one.
                created = await self.keys.create(survey.id, await repository.next_key_version(session, survey.id))
                key = await repository.insert_key(session, created) or await repository.active_key(session, survey.id)
                if key is None:
                    raise SubmissionUnavailable("The survey's keys could not be created")
            session_id = SubmissionSessionId(uuid4())
            issued_at = int(time.time())
            started_at = datetime.fromtimestamp(issued_at, UTC)
            expires_at = datetime.fromtimestamp(issued_at + self.issuer.lifetime, UTC)
            material = await generate_material(self.keys, key, session_id)
            token = self.issuer.issue(material.public_key, material.locator, self.namespace, key.protocol_version, definitions, issued_at)
            subject, recognition = await resolve_subject(
                session, user_id, survey.project_id, link.assigned_subject_id if link else None, recognition_token
            )
            completion_token = token_urlsafe(32)
            record = SubmissionSession(
                project_id=survey.project_id,
                survey_id=survey.id,
                survey_version_id=version.id,
                response_store_id=store.id,
                store_namespace=self.namespace,
                completion_token_hash=sha256(completion_token.encode()).hexdigest(),
                link_id=link.id if link else None,
                project_subject_id=subject.id,
                expires_at=expires_at,
                key_version=key.version,
                protocol_version=key.protocol_version,
                session_public_key=material.public_key,
                protected_private_key=material.protected_private_key,
                protected_response_locator=material.protected_locator,
            )
            await repository.create_session(session, session_id, record, started_at)
            response = StartSessionResponse(
                started_at=started_at,
                expires_at=expires_at,
                survey_version_id=version.id,
                survey_content=cast(dict, version.content),
                subject_code=subject.subject_code,
                submission_token=token,
                completion_token=completion_token,
            )
        return response, recognition

    async def complete(self, session: AsyncSession, response_session: AsyncSession, data: CompleteSessionRequest) -> CompleteSessionResponse:
        async with session.begin():
            record = await repository.lock_completion(session, sha256(data.completion_token.encode()).hexdigest())
            if record is None:
                raise SessionNotFoundError
            if record.session_status == "completed":
                if record.completion_revision != int(data.revision):
                    raise SnapshotRevisionError
                return CompleteSessionResponse(completed_at=cast(Timestamp, record.completed_at), revision=data.revision)
            if record.expires_at <= datetime.now(UTC):
                raise SessionExpiredError
            if record.session_status != "in_progress":
                raise SessionStateError
            key = await repository.get_key(session, record.survey_id, record.key_version)
            locator = await self.recovery.locator(record, key)
            async with response_session.begin():
                stored = await responses.revision(response_session, locator)
            if stored != (record.protocol_version, int(data.revision)):
                raise SnapshotRevisionError
            completed_at = max(datetime.now(UTC), record.started_at)
            await repository.mark_completed(session, record.id, int(data.revision), completed_at)
            return CompleteSessionResponse(completed_at=completed_at, revision=data.revision)
