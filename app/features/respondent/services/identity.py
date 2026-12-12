"""Read-only respondent authorisation and signed identity planning."""

from datetime import UTC, datetime
from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import Row

from app.capabilities.survey_access.tokens import (
    RECOGNITION_MAX_AGE,
    BindSubject,
    CreateSubject,
    IdentityOperation,
    IdentityPlan,
    ReuseSubject,
    RotateRecognition,
)
from app.features.respondent.errors import (
    LinkAccountMismatchError,
    LinkAlreadyUsedError,
    LinkAssignmentRequiredError,
    LinkAuthRequiredError,
    LinkEmailMismatchError,
    LinkEmailRequiredError,
    LinkExpiredError,
    LinkInactiveError,
    LinkNotFoundError,
    PrivateSurveyGeneralLinkError,
    SubjectResolutionError,
    SurveyNoResponseStoreError,
    SurveyNotPublishedError,
)
from app.features.respondent.schemas import Identity, PublishedVersion, identity_of
from app.helpers import require
from app.models.orm import ProjectSubject, Survey, SurveyLink, SurveyVersion
from app.models.schema.responses import stored_document
from app.models.schema.types import SubjectId, UserId

COOKIE_NAME = "flowform_subject_recognition"
COOKIE_MAX_AGE = RECOGNITION_MAX_AGE


def assigned_subject(user_id: UserId | None, row: Row) -> ProjectSubject:
    """Authorise an authenticated invitation without changing ownership."""
    if user_id is None:
        raise LinkAuthRequiredError
    assigned, subject = row.assigned, row.target
    if assigned is None or subject is None:
        raise LinkAssignmentRequiredError
    owners = {assigned.user_id, subject.user_id} - {None}
    if owners - {user_id}:
        raise LinkAccountMismatchError
    if owners:
        return subject
    if assigned.contact_email is None:
        raise LinkEmailRequiredError
    if row.account_email is None or row.account_email.casefold() != assigned.contact_email.casefold():
        raise LinkEmailMismatchError
    return subject


def chosen_subject(user_id: UserId | None, row: Row, link: SurveyLink | None, identity: Identity) -> tuple[ProjectSubject | None, bool]:
    """The entry's existing subject, if any, and whether the caller may bind it."""
    match link:
        case SurveyLink(link_type="authenticated"):
            return assigned_subject(user_id, row), True
        case SurveyLink(assigned_subject_id=assigned_id) if assigned_id is not None:
            return require(row.target, SubjectResolutionError), False
    browser = identity.browser_subject
    if identity.account_subject is None and browser is not None and (user_id is None or browser.user_id in (None, user_id)):
        return browser, True
    return identity.account_subject, True


def plan_identity(user_id: UserId | None, row: Row, link: SurveyLink | None) -> IdentityPlan:
    """Decide identity, merges and browser rotation from the resolution's one read."""
    identity = identity_of(row)
    recognized, previous, browser = identity.recognition, identity.account_subject, identity.browser_subject
    subject, can_bind = chosen_subject(user_id, row, link, identity)

    operation: ReuseSubject | CreateSubject | BindSubject
    if subject is None:
        subject_id, subject_code = SubjectId(uuid4()), token_urlsafe(12)
        operation = CreateSubject(user_id=user_id)
    elif can_bind and user_id is not None and subject.user_id is None:
        subject_id, subject_code = subject.id, subject.subject_code
        transfer_from = previous.id if previous is not None and previous.id != subject_id else None
        operation = BindSubject(user_id=user_id, transfer_from=transfer_from)
    else:
        subject_id, subject_code = subject.id, subject.subject_code
        operation = ReuseSubject(user_id=user_id, expected_owner=subject.user_id)

    rotate = recognized is None or recognized.subject.id != subject_id
    return IdentityPlan(
        subject_id=subject_id,
        subject_code=subject_code,
        operation=operation,
        anonymous_source=anonymous_source(subject_id, browser, operation),
        recognition=RotateRecognition(revoke_token_hash=recognized.token_hash if recognized is not None else None) if rotate else None,
    )


def anonymous_source(subject_id: SubjectId, browser: ProjectSubject | None, operation: IdentityOperation) -> SubjectId | None:
    """The unowned browser subject to merge, unless the plan already uses it."""
    transfer_from = operation.transfer_from if isinstance(operation, BindSubject) else None
    if browser is None or browser.user_id is not None or browser.id in (subject_id, transfer_from):
        return None
    return browser.id


def validate_link(link: SurveyLink) -> None:
    """Enforce link requirements shared by resolution and verification."""

    assigned = link.assigned_subject_id is not None
    if not link.is_active:
        raise LinkInactiveError

    if link.expires_at is not None and link.expires_at <= datetime.now(UTC):
        raise LinkExpiredError

    if assigned and link.used_at is not None:
        raise LinkAlreadyUsedError

    if not assigned and link.link_type != "general":
        raise LinkAssignmentRequiredError


def validate_entry(survey: Survey, version: SurveyVersion | None, content_json: str | None, link: SurveyLink | None) -> PublishedVersion:
    """The published version, as sent, when this entry may use it: its
    document is the stored JSON text (``content_json``), passed on unparsed.
    Who may use an authenticated link is the caller's to check (see assigned_subject)."""
    if link is not None:
        validate_link(link)
        if link.link_type == "general" and survey.visibility == "private":
            raise PrivateSurveyGeneralLinkError
    elif survey.visibility != "public":
        raise LinkNotFoundError
    if version is None or version.status != "published" or version.deleted_at is not None or content_json is None:
        raise SurveyNotPublishedError
    if survey.default_response_store_id is None:
        raise SurveyNoResponseStoreError
    return PublishedVersion(version_id=version.id, content=stored_document(content_json))
