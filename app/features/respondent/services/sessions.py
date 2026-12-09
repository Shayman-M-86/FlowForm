"""Core-owned issuance and completion. Saves never call this service.

A session starts from a survey access token that respondent resolution
issued: it already checked the link or public survey and established the
subject, so start trusts it. Start consumes a single-use link once the session
is created; a link already consumed refuses the start and rolls it back."""

import time
from datetime import UTC, datetime
from secrets import token_urlsafe
from typing import cast
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.services import FeatureService
from app.capabilities.encryption.errors import UnsupportedDefinitionError
from app.capabilities.encryption.material import generate_material
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.encryption.tokens import (
    SubmissionIssuer,
    SubmissionUnavailable,
)
from app.capabilities.survey_access.tokens import SurveyAccess
from app.features.respondent.errors import (
    LinkAlreadyUsedError,
    SessionExpiredError,
    SessionNotFoundError,
    SessionStateError,
    SnapshotRevisionError,
    SurveyNoResponseStoreError,
    SurveyUnavailableError,
)
from app.features.respondent.repositories import sessions as repository
from app.features.respondent.repositories.sessions import StartContext
from app.features.respondent.schemas import (
    CompleteSessionRequest,
    CompleteSessionResponse,
    StartSessionRequest,
    StartSessionResponse,
)
from app.features.respondent.services.identity import token_hash
from app.models.orm import ProjectSubject, ResponseStore, SubmissionSession, SurveyKeyVersion, SurveyVersion
from app.models.schema.survey_document import AnswerDefinition, SurveyContent
from app.models.schema.survey_document.validation.compile import compile_definitions
from app.models.schema.types import SubmissionSessionId, SurveyId, Timestamp, UserId
from app.repositories import responses


def definitions_of(content: SurveyContent) -> tuple[AnswerDefinition, ...]:
    """The content's answer definitions, or UnsupportedDefinitionError when a
    stored document cannot be compiled."""
    try:
        return compile_definitions(content)
    except ValueError as error:
        raise UnsupportedDefinitionError from error


def check_context(context: StartContext) -> tuple[SurveyVersion, str, ResponseStore, ProjectSubject]:
    """The version, its document's stored JSON text, the store and the subject
    a session needs. Access was checked when the token was issued; this checks
    only what may have changed since."""
    version, content_json, store, subject = context.version, context.content_json, context.store, context.subject
    if version is None or content_json is None or subject is None:
        raise SurveyUnavailableError
    if store is None:
        raise SurveyNoResponseStoreError
    if store.connection_reference != {"bind_key": "response"}:
        raise SubmissionUnavailable("The response destination is not configured on this deployment")
    return version, content_json, store, subject


async def create_first_key(session: AsyncSession, survey_id: SurveyId, keys: SurveyKeys) -> SurveyKeyVersion:
    """Create the survey's first key. A session starting at the same moment
    may insert it first; then use that one."""
    created = await keys.create(survey_id, await repository.next_key_version(session, survey_id))

    key = await repository.insert_key(session, created) or await repository.active_key(session, survey_id)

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
        access: SurveyAccess,
        keys: SurveyKeys,
        issuer: SubmissionIssuer,
        recovery: ResponseRecovery,
    ) -> None:
        self.access = access
        self.keys = keys
        self.issuer = issuer
        self.recovery = recovery
        self.namespace = recovery.namespace

    # flowcheck: ignore[FF-C-004] key provisioning, protected material, issued credentials, session insertion and single-use consumption share one transaction
    async def start(self, session: AsyncSession, user_id: UserId | None, data: StartSessionRequest) -> StartSessionResponse:
        access = self.access.verify(data.access_token, user_id)
        self.issuer.require_enabled()

        async with session.begin():
            context = await repository.get_start_context(session, access)
            if context is None:
                raise SurveyUnavailableError
            version, content_json, store, subject = check_context(context)
            survey = context.survey

            # The answer definitions come from the validated document.
            definitions = definitions_of(SurveyContent.model_validate_json(content_json))
            key = context.key or await create_first_key(session, survey.id, self.keys)

            session_id = SubmissionSessionId(uuid4())
            issued_at = int(time.time())
            started_at = datetime.fromtimestamp(issued_at, UTC)
            expires_at = datetime.fromtimestamp(issued_at + self.issuer.lifetime, UTC)

            material = await generate_material(self.keys, key, session_id)
            token = self.issuer.issue(material.public_key, material.locator, self.namespace, key.protocol_version, definitions, issued_at)

            completion_token = token_urlsafe(32)
            record = SubmissionSession.create(
                session_id,
                survey=survey,
                version=version,
                store=store,
                key=key,
                material=material,
                subject=subject,
                link_id=access.link_id,
                store_namespace=self.namespace,
                completion_token_hash=token_hash(completion_token),
                started_at=started_at,
                expires_at=expires_at,
            )
            await repository.create_session(session, record)

            if access.single_use and access.link_id is not None and await repository.consume_link(session, access.link_id) is None:
                raise LinkAlreadyUsedError

        return StartSessionResponse(
            started_at=started_at,
            expires_at=expires_at,
            subject_code=subject.subject_code,
            submission_token=token,
            completion_token=completion_token,
        )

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
