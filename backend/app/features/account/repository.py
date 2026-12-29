"""Account provisioning and invitations addressed to the acting user's email."""

import msgspec
from asyncpg import Connection

from app.database.integrity import constraint_errors
from app.features.account.errors import AlreadyMemberError
from app.features.account.schemas import InvitationPreviewResponse, MembershipResponse, MyInvitationResponse, ProvisionUserRequest
from app.helpers import require
from app.models.schema.types import DisplayName, Email, InvitationId, ProjectId, ProjectRoleId, UserId
from app.repositories.users import Identity

MEMBERSHIP_CONSTRAINTS = {"uq_project_memberships_user_project": AlreadyMemberError}


class Account(Identity, frozen=True):
    id: UserId
    display_name: DisplayName | None


class AcceptedInvitation(msgspec.Struct, frozen=True):
    project_id: ProjectId
    role_id: ProjectRoleId | None


_GET_ACCOUNT = "SELECT id, auth0_user_id, email, display_name, email_verified FROM users WHERE id = $1"


async def get_account(conn: Connection, user_id: UserId) -> Account | None:
    row = await conn.fetchrow(_GET_ACCOUNT, user_id)
    return None if row is None else Account(**row)


_SET_DISPLAY_NAME = "UPDATE users SET display_name = $2 WHERE id = $1"


async def set_display_name(conn: Connection, user_id: UserId, display_name: DisplayName) -> None:
    await conn.execute(_SET_DISPLAY_NAME, user_id, display_name)


_CHANGE_EMAIL = "UPDATE users SET email = $2, email_verified = false WHERE id = $1"


async def change_email(conn: Connection, user_id: UserId, email: Email) -> None:
    await conn.execute(_CHANGE_EMAIL, user_id, email)


_OWNS_PROJECTS = """
    SELECT EXISTS (
        SELECT 1 FROM project_memberships m
        JOIN project_roles r ON r.project_id = m.project_id AND r.id = m.role_id
        WHERE m.user_id = $1 AND r.is_system_role
    )
"""


async def owns_projects(conn: Connection, user_id: UserId) -> bool:
    return bool(await conn.fetchval(_OWNS_PROJECTS, user_id))


_DELETE_USER = "DELETE FROM users WHERE id = $1"


async def delete_user(conn: Connection, user_id: UserId) -> None:
    await conn.execute(_DELETE_USER, user_id)


_CREATE_USER = """
    INSERT INTO users (auth0_user_id, email, email_verified, display_name)
    VALUES ($1, $2, $3, $4) ON CONFLICT (auth0_user_id) DO NOTHING RETURNING id
"""
_FIND_USER = "SELECT id FROM users WHERE auth0_user_id = $1"


async def create_or_get_user(conn: Connection, user: ProvisionUserRequest) -> UserId:
    created = await conn.fetchval(_CREATE_USER, user.auth0_user_id, user.email, user.email_verified, user.display_name)
    if created is not None:
        return created
    # A new statement sees the concurrent insert that won the conflict.
    existing = await conn.fetchval(_FIND_USER, user.auth0_user_id)
    if existing is None:
        raise RuntimeError("Provisioned user disappeared after an insert conflict")
    return existing


_LIST_PENDING = """
    SELECT i.id, i.project_id, p.name AS project_name, i.role_id, i.invite_message AS message,
           i.invited_by_user_id, u.display_name AS invited_by_name, i.expires_at, i.created_at
    FROM project_invitations i
    JOIN projects p ON p.id = i.project_id
    LEFT JOIN users u ON u.id = i.invited_by_user_id
    WHERE lower(i.invited_email) = $1 AND i.status = 'pending'
    ORDER BY i.created_at, i.id
"""


async def list_pending(conn: Connection, email: Email) -> list[MyInvitationResponse]:
    return [MyInvitationResponse(**row) for row in await conn.fetch(_LIST_PENDING, email.lower())]


# The hash has no unique index. A scalar subquery rejects ambiguous tokens.
_FIND_INVITATION = "SELECT (SELECT id FROM project_invitations WHERE token_hash = $1)"


async def find_by_token(conn: Connection, token_hash: str) -> InvitationId | None:
    return await conn.fetchval(_FIND_INVITATION, token_hash)


_GET_PREVIEW = """
    SELECT i.invited_email AS email, p.name AS project_name, u.display_name AS invited_by_name, i.status, i.expires_at
    FROM project_invitations i
    JOIN projects p ON p.id = i.project_id
    LEFT JOIN users u ON u.id = i.invited_by_user_id
    WHERE i.id = (SELECT id FROM project_invitations WHERE token_hash = $1)
"""


async def get_preview(conn: Connection, token_hash: str) -> InvitationPreviewResponse | None:
    row = await conn.fetchrow(_GET_PREVIEW, token_hash)
    return None if row is None else InvitationPreviewResponse(**row)


_ACCEPT_PENDING = """
    UPDATE project_invitations SET status = 'accepted', accepted_by_user_id = $3, accepted_at = now()
    WHERE id = $1 AND lower(invited_email) = $2 AND status = 'pending'
    RETURNING project_id, role_id
"""


async def accept_pending(conn: Connection, user_id: UserId, email: Email, invitation_id: InvitationId) -> AcceptedInvitation | None:
    row = await conn.fetchrow(_ACCEPT_PENDING, invitation_id, email.lower(), user_id)
    return None if row is None else AcceptedInvitation(**row)


_DECLINE_PENDING = """
    UPDATE project_invitations SET status = 'declined'
    WHERE id = $1 AND lower(invited_email) = $2 AND status = 'pending' RETURNING id
"""


async def decline_pending(conn: Connection, email: Email, invitation_id: InvitationId) -> bool:
    return await conn.fetchval(_DECLINE_PENDING, invitation_id, email.lower()) is not None


_INSERT_MEMBERSHIP = """
    INSERT INTO project_memberships (project_id, user_id, role_id) VALUES ($1, $2, $3)
    RETURNING id, project_id, role_id, status, created_at AS joined_at
"""


async def insert_membership(conn: Connection, user_id: UserId, invitation: AcceptedInvitation) -> MembershipResponse:
    with constraint_errors(MEMBERSHIP_CONSTRAINTS):
        row = await conn.fetchrow(_INSERT_MEMBERSHIP, invitation.project_id, user_id, invitation.role_id)
    row = require(row, RuntimeError)
    return MembershipResponse(**row)
