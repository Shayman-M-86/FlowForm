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
from app.capabilities.encryption.tokens import (
    SubmissionIssuer,
    SubmissionUnavailable,
)
from app.capabilities.encryption.validation import compile_definitions
from app.capabilities.respondents.errors import (
    LinkAlreadyUsedError,
    LinkNotFoundError,
    SurveyNoResponseStoreError,
)
from app.capabilities.respondents.service import (
    resolve_subject,
    validate_entry,
)
from app.features.submission_sessions import repository
from app.features.submission_sessions.errors import (
    SessionExpiredError,
    SessionNotFoundError,
    SessionStateError,
    SnapshotRevisionError,
)
from app.features.submission_sessions.repository import Entry
from app.features.submission_sessions.schemas import (
    CompleteSessionRequest,
    CompleteSessionResponse,
    StartSessionRequest,
    StartSessionResponse,
)
from app.models.orm import ResponseStore, SubmissionSession, SurveyKeyVersion, SurveyVersion
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SubmissionSessionId, SurveyId, Timestamp, UserId
from app.repositories import responses


def token_hash(token: str) -> str:
    """How recognition and completion tokens are stored: their SHA-256 hex digest."""
    return sha256(token.encode()).hexdigest()


async def resolve_entry(
    session: AsyncSession,
    user_id: UserId | None,
    data: StartSessionRequest,
    recognition_token: str | None,
) -> tuple[Entry, SurveyVersion, SurveyContent, ResponseStore]:
    """The entry, with the published version, its content and the store it was checked to have."""
    recognition_hash = token_hash(recognition_token) if recognition_token is not None else None

    entry = await repository.get_entry(
        session, user_id, data.access, recognition_hash
    )

    if entry is None:
        raise LinkNotFoundError

    link = entry.link
    store = entry.store

    version, content = validate_entry(
        entry.survey,
        entry.version,
        link,
        user_id,
        entry.assigned_user_id,
    )

    if store is None:
        raise SurveyNoResponseStoreError

    if store.connection_reference != {"bind_key": "response"}:
        raise SubmissionUnavailable(
            "The response destination is not configured on this deployment"
        )

    if (
        link is not None
        and link.assigned_subject_id is not None
        and await repository.consume_link(session, link.id) is None
    ):
        raise LinkAlreadyUsedError

    return entry, version, content, store


async def create_first_key(
    session: AsyncSession, survey_id: SurveyId, keys: SurveyKeys
) -> SurveyKeyVersion:
    """Create the survey's first key. A session starting at the same moment
    may insert it first; then use that one."""
    created = await keys.create(
        survey_id, await repository.next_key_version(session, survey_id)
    )

    key = (
        await repository.insert_key(session, created)
        or await repository.active_key(session, survey_id)
    )

    if key is None:
        raise SubmissionUnavailable("The survey's keys could not be created")

    return key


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

    def __init__(
        self,
        keys: SurveyKeys,
        issuer: SubmissionIssuer,
        recovery: ResponseRecovery,
    ) -> None:
        self.keys = keys
        self.issuer = issuer
        self.recovery = recovery
        self.namespace = recovery.namespace

    async def start(
        self,
        session: AsyncSession,
        user_id: UserId | None,
        data: StartSessionRequest,
        recognition_token: str | None,
    ) -> tuple[StartSessionResponse, str | None]:
        self.issuer.require_enabled()

        async with session.begin():
            entry, version, content, store = await resolve_entry(
                session, user_id, data, recognition_token
            )

            survey = entry.survey
            link = entry.link

            definitions = compile_definitions(content)
            key = entry.key or await create_first_key(session, survey.id, self.keys)

            session_id = SubmissionSessionId(uuid4())
            issued_at = int(time.time())
            started_at = datetime.fromtimestamp(issued_at, UTC)
            expires_at = datetime.fromtimestamp(
                issued_at + self.issuer.lifetime, UTC
            )

            material = await generate_material(self.keys, key, session_id)

            token = self.issuer.issue(
                material.public_key,
                material.locator,
                self.namespace,
                key.protocol_version,
                definitions,
                issued_at,
            )

            subject, recognition = await resolve_subject(
                session,
                user_id,
                survey.project_id,
                link.assigned_subject_id if link else None,
                entry.target,
                entry.identity,
            )

            completion_token = token_urlsafe(32)

            record = SubmissionSession.create(
                session_id,
                survey=survey,
                version=version,
                store=store,
                key=key,
                material=material,
                subject=subject,
                link=link,
                store_namespace=self.namespace,
                completion_token_hash=token_hash(completion_token),
                started_at=started_at,
                expires_at=expires_at,
            )

            await repository.create_session(session, record)

            response = StartSessionResponse(
                started_at=started_at,
                expires_at=expires_at,
                survey_version_id=version.id,
                survey_content=content,
                subject_code=subject.subject_code,
                submission_token=token,
                completion_token=completion_token,
            )

        return response, recognition

    async def complete(
        self,
        session: AsyncSession,
        response_session: AsyncSession,
        data: CompleteSessionRequest,
    ) -> CompleteSessionResponse:
        async with session.begin():
            record = await repository.lock_completion(
                session,
                token_hash(data.completion_token),
            )

            if record is None:
                raise SessionNotFoundError

            revision = int(data.revision)
            if already_completed(record, revision):
                return CompleteSessionResponse(
                    completed_at=cast(Timestamp, record.completed_at),
                    revision=data.revision,
                )

            key = await repository.get_key(
                session,
                record.survey_id,
                record.key_version,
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