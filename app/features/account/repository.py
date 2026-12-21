"""Queries on ``users`` rows: provisioning, and the acting user's own row; and
invitation queries from the invitee's side. An invitation is the acting user's
when it is addressed to their email, compared case-insensitively."""

from sqlalchemy import Row, String, bindparam, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.integrity import constraint_errors
from app.features.account.errors import AlreadyMemberError
from app.features.account.schemas import InvitationPreviewResponse, MembershipResponse, MyInvitationResponse, ProvisionUserRequest
from app.models.orm import Project, ProjectInvitation, ProjectMembership, ProjectRole, User
from app.models.schema.responses import from_row
from app.models.schema.types import DisplayName, Email, InvitationId, UserId

MEMBERSHIP_CONSTRAINTS = {"uq_project_memberships_user_project": AlreadyMemberError}

_GET_ACCOUNT = select(User.id, User.auth0_user_id, User.email, User.display_name, User.email_verified).where(User.id == bindparam("user_id"))


async def get_account(session: AsyncSession, user_id: UserId) -> Row | None:
    """The user's ``id``, ``auth0_user_id``, ``email``, ``display_name`` and ``email_verified``."""
    return (await session.execute(_GET_ACCOUNT, {"user_id": user_id})).one_or_none()


_SET_DISPLAY_NAME = (
    update(User).where(User.id == bindparam("user_id")).values(display_name=bindparam("display_name")).execution_options(synchronize_session=False)
)


async def set_display_name(session: AsyncSession, user_id: UserId, display_name: DisplayName) -> None:
    await session.execute(_SET_DISPLAY_NAME, {"user_id": user_id, "display_name": display_name})


_CHANGE_EMAIL = (
    update(User)
    .where(User.id == bindparam("user_id"))
    .values(email=bindparam("email"), email_verified=False)
    .execution_options(synchronize_session=False)
)


async def change_email(session: AsyncSession, user_id: UserId, email: Email) -> None:
    """A new address is unverified until the user proves it."""
    await session.execute(_CHANGE_EMAIL, {"user_id": user_id, "email": email})


_OWNS_PROJECTS = select(
    exists().where(
        ProjectMembership.user_id == bindparam("user_id"),
        ProjectRole.project_id == ProjectMembership.project_id,
        ProjectRole.id == ProjectMembership.role_id,
        ProjectRole.is_system_role,
    )
)


async def owns_projects(session: AsyncSession, user_id: UserId) -> bool:
    """Whether the user holds the Owner role (the system role) in any project."""
    return bool(await session.scalar(_OWNS_PROJECTS, {"user_id": user_id}))


_DELETE_USER = delete(User).where(User.id == bindparam("user_id")).execution_options(synchronize_session=False)


async def delete_user(session: AsyncSession, user_id: UserId) -> None:
    """Memberships go with the user; references elsewhere are cleared (``SCHEMA.md``)."""
    await session.execute(_DELETE_USER, {"user_id": user_id})


_CREATE_USER = (
    insert(User)
    .values(
        auth0_user_id=bindparam("auth0_user_id"),
        email=bindparam("email"),
        email_verified=bindparam("email_verified"),
        display_name=bindparam("display_name"),
    )
    .on_conflict_do_nothing(index_elements=[User.auth0_user_id])
    .returning(User.id)
    .execution_options(dml_strategy="orm")
)
_FIND_USER = select(User.id).where(User.auth0_user_id == bindparam("auth0_user_id"))


async def create_or_get_user(session: AsyncSession, user: ProvisionUserRequest) -> UserId:
    """Insert the user unless one already has this Auth0 ID; return its ID either way.

    A concurrent insert of the same Auth0 ID waits for the other transaction,
    then conflicts, so one Auth0 user never gets two rows. An existing row is
    left unchanged.
    """
    parameters = {
        "auth0_user_id": user.auth0_user_id,
        "email": user.email,
        "email_verified": user.email_verified,
        "display_name": user.display_name,
    }
    created = await session.scalar(_CREATE_USER, parameters)
    if created is not None:
        return created
    return (await session.execute(_FIND_USER, {"auth0_user_id": user.auth0_user_id})).scalar_one()


# ── Invitations ───────────────────────────────────────────────────────────────

# An invitation addressed to the user: ``email`` is their address, lower-cased.
# ``lower()`` has no SQL type of its own, so the parameter names its type.
ADDRESSED = func.lower(ProjectInvitation.invited_email) == bindparam("email", type_=String)

_LIST_PENDING = (
    select(
        ProjectInvitation.id,
        ProjectInvitation.project_id,
        Project.name.label("project_name"),
        ProjectInvitation.role_id,
        ProjectInvitation.invite_message.label("message"),
        ProjectInvitation.invited_by_user_id,
        User.display_name.label("invited_by_name"),
        ProjectInvitation.expires_at,
        ProjectInvitation.created_at,
    )
    .join(Project, Project.id == ProjectInvitation.project_id)
    .outerjoin(User, User.id == ProjectInvitation.invited_by_user_id)
    .where(ADDRESSED, ProjectInvitation.status == "pending")
    .order_by(ProjectInvitation.created_at, ProjectInvitation.id)
)


async def list_pending(session: AsyncSession, email: Email) -> list[MyInvitationResponse]:
    return [from_row(MyInvitationResponse, row) for row in (await session.execute(_LIST_PENDING, {"email": email.lower()})).mappings()]


_FIND_BY_TOKEN = select(ProjectInvitation.id).where(ProjectInvitation.token_hash == bindparam("token_hash"))


async def find_by_token(session: AsyncSession, token_hash: str) -> InvitationId | None:
    return await session.scalar(_FIND_BY_TOKEN, {"token_hash": token_hash})


_GET_PREVIEW = (
    select(
        ProjectInvitation.invited_email.label("email"),
        Project.name.label("project_name"),
        User.display_name.label("invited_by_name"),
        ProjectInvitation.status,
        ProjectInvitation.expires_at,
    )
    .join(Project, Project.id == ProjectInvitation.project_id)
    .outerjoin(User, User.id == ProjectInvitation.invited_by_user_id)
    .where(ProjectInvitation.token_hash == bindparam("token_hash"))
)


async def get_preview(session: AsyncSession, token_hash: str) -> InvitationPreviewResponse | None:
    row = (await session.execute(_GET_PREVIEW, {"token_hash": token_hash})).mappings().one_or_none()
    return None if row is None else from_row(InvitationPreviewResponse, row)


_ACCEPT_PENDING = (
    update(ProjectInvitation)
    .where(ProjectInvitation.id == bindparam("invitation_id"), ADDRESSED, ProjectInvitation.status == "pending")
    .values(status="accepted", accepted_by_user_id=bindparam("user_id"), accepted_at=func.now())
    .returning(ProjectInvitation.project_id, ProjectInvitation.role_id)
    .execution_options(synchronize_session=False)
)


async def accept_pending(session: AsyncSession, user_id: UserId, email: Email, invitation_id: InvitationId) -> Row | None:
    """Mark the invitation accepted by the user. Its ``project_id`` and
    ``role_id``, or None when no pending invitation with this id is addressed to
    ``email``."""
    parameters = {"user_id": user_id, "email": email.lower(), "invitation_id": invitation_id}
    return (await session.execute(_ACCEPT_PENDING, parameters)).one_or_none()


_DECLINE_PENDING = (
    update(ProjectInvitation)
    .where(ProjectInvitation.id == bindparam("invitation_id"), ADDRESSED, ProjectInvitation.status == "pending")
    .values(status="declined")
    .returning(ProjectInvitation.id)
    .execution_options(synchronize_session=False)
)


async def decline_pending(session: AsyncSession, email: Email, invitation_id: InvitationId) -> bool:
    """Whether a pending invitation with this id, addressed to ``email``, was declined."""
    return await session.scalar(_DECLINE_PENDING, {"email": email.lower(), "invitation_id": invitation_id}) is not None


_INSERT_MEMBERSHIP = (
    insert(ProjectMembership)
    .values(project_id=bindparam("project_id"), user_id=bindparam("user_id"), role_id=bindparam("role_id"))
    .returning(
        ProjectMembership.id,
        ProjectMembership.project_id,
        ProjectMembership.role_id,
        ProjectMembership.status,
        ProjectMembership.created_at.label("joined_at"),
    )
    .execution_options(dml_strategy="orm")
)


async def insert_membership(session: AsyncSession, user_id: UserId, invitation: Row) -> MembershipResponse:
    """The user's new membership of the invitation's project, with its role."""
    parameters = {"project_id": invitation.project_id, "user_id": user_id, "role_id": invitation.role_id}
    with constraint_errors(MEMBERSHIP_CONSTRAINTS):
        row = (await session.execute(_INSERT_MEMBERSHIP, parameters)).mappings().one()
    return from_row(MembershipResponse, row)
