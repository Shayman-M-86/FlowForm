"""Open a scoped live view without retaining a database connection while idle."""

import asyncio
import time
from collections.abc import AsyncGenerator

import msgspec
from litestar import Request
from litestar.exceptions import PermissionDeniedException
from litestar.response import ServerSentEventMessage

from app.api.guards import require_permission
from app.api.services import FeatureService
from app.capabilities.encryption.recovery import ResponseRecovery
from app.database.native import NativeDatabase
from app.features.submissions import repository
from app.features.submissions.errors import ResponseNotFoundError
from app.features.submissions.service import recovered_response
from app.helpers import require
from app.integrations.live import LiveUpdates, answer_topic, survey_topic
from app.models.schema.types import ProjectId, ResponseLocator, SubmissionSessionId, SurveyId
from app.repositories import responses


class LiveService(FeatureService):
    dependency_key = "live_service"

    def __init__(self, live: LiveUpdates, recovery: ResponseRecovery, core: NativeDatabase, response: NativeDatabase) -> None:
        self.live = live
        self.recovery = recovery
        self.core = core
        self.response = response

    async def open(
        self, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId | None, request: Request
    ) -> AsyncGenerator[bytes | ServerSentEventMessage]:
        if session_id is None:
            return self.events(request, survey_topic(survey_id))
        async with self.core.acquire() as conn:
            record = require(await repository.get_material(conn, project_id, survey_id, session_id), ResponseNotFoundError)
        locator = await self.recovery.locator(record, record.linkage_key)

        return self.events(request, answer_topic(locator), (project_id, survey_id, session_id, locator))

    async def initial(self, project: ProjectId, survey: SurveyId, session: SubmissionSessionId, locator: ResponseLocator) -> bytes:
        # Completion or deletion may have committed while the locator was opening.
        async with self.core.acquire() as conn:
            record = await repository.get_material(conn, project, survey, session)
        if record is None:
            return b'{"type":"deleted"}'
        async with self.response.acquire() as conn:
            row = await responses.get_response(conn, locator)
        result = await recovered_response(self.recovery, record, row, locator)
        return msgspec.json.encode({"type": "initial", "response": result})

    async def events(
        self, request: Request, topic: str, source: tuple[ProjectId, SurveyId, SubmissionSessionId, ResponseLocator] | None = None
    ) -> AsyncGenerator[bytes | ServerSentEventMessage]:
        expiry = request.auth.get("exp", 0)
        if time.time() >= expiry:
            return
        check_at = time.monotonic() + 30
        with self.live.subscribe(topic) as queue:
            # Subscribe before reading so saves during recovery are queued.
            payload = await self.initial(*source) if source else b'{"type":"ready"}'
            while time.time() < expiry:
                if time.monotonic() >= check_at:
                    try:
                        await require_permission(request, request.route_handler)
                    except PermissionDeniedException:
                        yield b'{"type":"denied"}'
                        return
                    self.live.renew(topic)
                    check_at = time.monotonic() + 30
                if time.time() >= expiry:
                    return
                yield payload or ServerSentEventMessage(comment="heartbeat", data=None)
                try:
                    async with asyncio.timeout(min(12, expiry - time.time(), check_at - time.monotonic())):
                        payload = await queue.get()
                except TimeoutError:
                    payload = b""
