from litestar import Router, put
from litestar.datastructures import CacheControlHeader
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.database.sessions import DbSession
from app.features.submission_snapshots.schemas import SavedSnapshot, SaveSnapshotRequest
from app.features.submission_snapshots.service import SnapshotService
from app.models.schema.survey_document.validation.submissions import MAX_REQUEST_BYTES


# flowcheck: ignore[FF-C-007] this save verifies its credential and every supported answer type before encryption and its one conditional write
@put("/snapshot", opt={"exclude_from_auth": True}, request_max_body_size=MAX_REQUEST_BYTES, cache_control=CacheControlHeader(no_store=True))
async def save_snapshot(
    data: JSONBody[SaveSnapshotRequest], response_session: DbSession, snapshot_service: NamedDependency[SnapshotService]
) -> SavedSnapshot:
    return await snapshot_service.save(response_session, data)


router = Router(path="/respondent/submission-sessions/current", route_handlers=[save_snapshot], tags=["Submission snapshots"])
