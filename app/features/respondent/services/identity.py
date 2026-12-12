"""Read-only respondent authorisation and signed identity planning."""

from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import Row

from app.capabilities.survey_access.tokens import RECOGNITION_MAX_AGE, IdentityPlan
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
from app.features.respondent.schemas import Identity, PublishedVersion, Recognition, identity_of
from app.models.orm import ProjectSubject, Survey, SurveyLink, SurveyVersion
from app.models.schema.responses import stored_document
from app.models.schema.types import SubjectId, UserId

COOKIE_NAME = "flowform_subject_recognition"
COOKIE_MAX_AGE = RECOGNITION_MAX_AGE


def token_hash(token: str) -> str:
    """How browser recognition and completion tokens are stored: their SHA-256 hex digest."""
    return sha256(token.encode()).hexdigest()


def assigned_subject(user_id: UserId | None, row: Row) -> ProjectSubject:
    """Authorise an authenticated invitation without changing ownership."""
    if user_id is None:
        raise LinkAuthRequiredError
    assigned, subject = row.assigned, row.target
    if assigned is None or subject is None:
        raise LinkAssignmentRequiredError
    if assigned.user_id not in (None, user_id) or subject.user_id not in (None, user_id):
        raise LinkAccountMismatchError
    if subject.user_id != user_id and assigned.user_id is None:
        if assigned.contact_email is None:
            raise LinkEmailRequiredError
        if row.account_email is None or row.account_email.casefold() != assigned.contact_email.casefold():
            raise LinkEmailMismatchError
    return subject


def subject_for(user_id: UserId | None, row: Row, link: SurveyLink | None, identity: Identity) -> ProjectSubject | None:
    assigned = link is not None and link.assigned_subject_id is not None
    if link is not None and link.link_type == "authenticated":
        return assigned_subject(user_id, row)
    if assigned:
        subject = row.target
        if subject is None:
            raise SubjectResolutionError
    else:
        return identity.account_subject or browser_subject(user_id, identity.recognition)

    return subject


def anonymous_source(target: SubjectId, recognized: Recognition | None) -> SubjectId | None:
    source = browser_subject(None, recognized)
    if source is None or source.id == target or source.user_id is not None:
        return None
    return source.id


def plan_identity(user_id: UserId | None, row: Row, link: SurveyLink | None) -> tuple[SubjectId, IdentityPlan]:
    """Decide identity, merges and browser rotation from the resolution's one read."""
    identity = identity_of(row)
    recognized, previous = identity.recognition, identity.account_subject
    subject = subject_for(user_id, row, link, identity)
    assigned = link is not None and link.assigned_subject_id is not None
    subject_id = subject.id if subject is not None else SubjectId(uuid4())
    owner = subject.user_id if subject is not None else user_id
    bind = user_id is not None and owner is None and (not assigned or (link is not None and link.link_type == "authenticated"))
    account = previous.id if bind and previous is not None and previous.id != subject_id else None
    merges = [account] if account is not None else []
    rotate = recognized is None or recognized.subject.id != subject_id
    source = anonymous_source(subject_id, recognized)
    if source is not None and source not in merges:
        merges.append(source)
    return subject_id, IdentityPlan(
        subject_code=subject.subject_code if subject is not None else token_urlsafe(12),
        subject_user_id=owner,
        create=subject is None,
        bind=bind,
        merge=tuple(merges),
        account_subject_id=account,
        rotate_recognition=rotate,
        revoke_token_hash=recognized.token_hash if rotate and recognized is not None else None,
    )


def validate_link(link: SurveyLink) -> None:
    """Enforce link requirements shared by resolution and verification."""

    now = datetime.now(UTC)
    if not link.is_active:
        raise LinkInactiveError

    if link.expires_at is not None and link.expires_at <= now:
        raise LinkExpiredError

    if link.assigned_subject_id is not None and link.used_at is not None:
        raise LinkAlreadyUsedError

    if link.link_type != "general" and link.assigned_subject_id is None:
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


def browser_subject(user_id: UserId | None, recognized: Recognition | None) -> ProjectSubject | None:
    if recognized is None:
        return None
    
    subject = recognized.canonical or recognized.subject
    
    if user_id is None:
        return subject
    
    if subject.user_id in (None, user_id):
        return subject
    
    return None
