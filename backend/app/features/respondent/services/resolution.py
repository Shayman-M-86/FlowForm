"""One database read authorises an entry and signs the work submission start will execute."""

from datetime import UTC, datetime

from asyncpg import Connection
from flowform_cache import SurveyPublicKeyCache

from app.api.pagination import offset
from app.api.services import FeatureService
from app.capabilities.encryption.errors import SubmissionUnavailable, UnsupportedDefinitionError
from app.capabilities.survey_access.tokens import SurveyAccess, SurveyAccessGrant
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.database.integrity import constraint_errors
from app.features.respondent.errors import (
    LinkAccountMismatchError,
    LinkEmailMismatchError,
    LinkEmailRequiredError,
    LinkNotFoundError,
    SurveyNoResponseStoreError,
    SurveyNotPublishedError,
)
from app.features.respondent.repositories import resolution as repository
from app.features.respondent.schemas import (
    PublicSurveyPageResponse,
    PublishedVersion,
    ResolvedSurveyResponse,
    RespondentSurvey,
    SurveyAccessToken,
)
from app.features.respondent.services.identity import access_account, validate_link
from app.helpers import encode_base64url, require
from app.models.schema.responses import stored_document
from app.models.schema.types import Slug, UserId


async def list_public_surveys(conn: Connection, page: int, page_size: int) -> PublicSurveyPageResponse:
    records = await repository.list_public(conn, offset(page, page_size), page_size)
    total = await repository.count_public(conn)
    return PublicSurveyPageResponse(items=records, total=total, page=page, page_size=page_size)


class RespondentLinkService(FeatureService):
    dependency_key = "respondent_link_service"

    def __init__(self, invitations: SurveyInvitations, access: SurveyAccess) -> None:
        self.invitations = invitations
        self.access = access

    def resolve(self, user_id: UserId | None, cache: SurveyPublicKeyCache, entry: repository.Entry) -> ResolvedSurveyResponse:
        """Issue a grant only for a published document with a usable store and key."""
        link = entry if isinstance(entry, repository.LinkedEntry) else None
        if entry.version_id is None or entry.content_json is None:
            raise SurveyNotPublishedError
        store_id = require(entry.response_store_id, SurveyNoResponseStoreError)
        definitions = require(entry.answer_definitions, UnsupportedDefinitionError)
        if entry.key_version is None or entry.protocol_version is None or entry.public_key is None or entry.linkage_public_key is None:
            raise SubmissionUnavailable("The survey has no active encryption key")
        digest = cache.insert(entry.survey_id, entry.key_version, entry.protocol_version, entry.public_key, entry.linkage_public_key)
        token, expires_at = self.access.issue(
            SurveyAccessGrant(
                project_id=entry.project_id,
                survey_id=entry.survey_id,
                version_id=entry.version_id,
                user_id=user_id,
                response_store_id=store_id,
                link_id=link.link_id if link else None,
                assigned_subject_id=link.assigned_subject_id if link else None,
                key_version=entry.key_version,
                public_keys_digest=encode_base64url(digest),
                answer_definitions=definitions,
            ),
            link.expires_at if link else None,
        )
        return ResolvedSurveyResponse(
            survey=RespondentSurvey(id=entry.survey_id, title=entry.title),
            published_version=PublishedVersion(version_id=entry.version_id, content=stored_document(entry.content_json)),
            access=SurveyAccessToken(token=token, expires_at=datetime.fromtimestamp(expires_at, UTC)),
        )

    async def resolve_link(self, conn: Connection, user_id: UserId | None, cache: SurveyPublicKeyCache, invitation: str) -> ResolvedSurveyResponse:
        claims = self.invitations.verify(invitation)
        entry = require(await repository.get_entry(conn, claims.link_id), LinkNotFoundError)
        validate_link(entry, claims)
        return self.resolve(access_account(user_id, entry), cache, entry)

    async def associate(self, conn: Connection, user_id: UserId, invitation: str) -> None:
        claims = self.invitations.verify(invitation)
        async with conn.transaction():
            row = require(await repository.association(conn, user_id, claims.link_id), LinkNotFoundError)
            validate_link(row, claims)
            if row.assigned_user_id == user_id:
                return
            if row.assigned_user_id is not None or row.canonical_subject_id is not None:
                raise LinkAccountMismatchError
            if not row.contact_email:
                raise LinkEmailRequiredError
            if not row.email_verified or row.email.casefold() != row.contact_email.casefold():
                raise LinkEmailMismatchError
            with constraint_errors({"uq_project_subjects_project_user": LinkAccountMismatchError}):
                if not await repository.associate_account(conn, user_id, claims.link_id, row):
                    raise LinkAccountMismatchError

    async def resolve_public(self, conn: Connection, cache: SurveyPublicKeyCache, public_slug: Slug) -> ResolvedSurveyResponse:
        entry = require(await repository.get_public_entry(conn, public_slug), LinkNotFoundError)
        return self.resolve(None, cache, entry)
