"""Native asyncpg alternative to the project invitations repository.

The caller owns the connection and transaction. Sending keeps the facts read,
insert and email delivery inside the same connection.transaction() block.
"""

import asyncpg
import msgspec

from app.database.integrity import constraint_errors
from app.features.projects.errors import ProjectNotFoundError, ProjectRoleNotFoundError
from app.features.projects.schemas import InvitationResponse, SendInvitationRequest
from app.models.schema.types import InvitationId, ProjectId, UserId


class SendFacts(msgspec.Struct, frozen=True):
    project_name: str
    is_member: bool
    role_is_system: bool | None  # No role requested or no matching project role.


_LIST_PENDING = """
    SELECT i.id, i.invited_email AS email, i.role_id, i.invite_message AS message,
           i.invited_by_user_id, u.display_name AS invited_by_name, i.created_at
    FROM project_invitations AS i
    LEFT JOIN users AS u ON u.id = i.invited_by_user_id
    WHERE i.project_id = $1 AND i.status = 'pending'
    ORDER BY i.created_at, i.id
"""


async def list_pending(conn: asyncpg.Connection, project_id: ProjectId) -> list[InvitationResponse]:
    rows = await conn.fetch(_LIST_PENDING, project_id)
    return [InvitationResponse(**row) for row in rows]


_GET_SEND_FACTS = """
    SELECT p.name AS project_name,
           EXISTS (
               SELECT 1
               FROM project_memberships AS m
               JOIN users AS u ON u.id = m.user_id
               WHERE m.project_id = p.id AND lower(u.email) = $2
           ) AS is_member,
           r.is_system_role AS role_is_system
    FROM projects AS p
    LEFT JOIN project_roles AS r ON r.project_id = p.id AND r.id = $3
    WHERE p.id = $1
"""


async def get_send_facts(conn: asyncpg.Connection, project_id: ProjectId, data: SendInvitationRequest) -> SendFacts | None:
    """Return None only if the project does not exist."""
    row = await conn.fetchrow(_GET_SEND_FACTS, project_id, data.email.lower(), data.role_id)
    return None if row is None else SendFacts(**row)


# Either reference can disappear between the facts read and the insert.
MISSING_REFERENCE = {
    "project_invitations_project_id_fkey": ProjectNotFoundError,
    "fk_project_invitations_role_same_project": ProjectRoleNotFoundError,
}

_INSERT_INVITATION = """
    INSERT INTO project_invitations
        (project_id, invited_email, role_id, invited_by_user_id, invite_message, token_hash)
    VALUES ($1, $2, $3, $4, $5, $6)
    ON CONFLICT (project_id, lower(invited_email)) WHERE status = 'pending' DO NOTHING
    RETURNING id, invited_email AS email, role_id, invite_message AS message,
              invited_by_user_id, (SELECT display_name FROM users WHERE id = $4) AS invited_by_name,
              created_at
"""


async def insert_invitation(
    conn: asyncpg.Connection,
    user_id: UserId,
    project_id: ProjectId,
    data: SendInvitationRequest,
    token_hash: str,
) -> InvitationResponse | None:
    """Return None if another pending invitation already covers this email."""
    with constraint_errors(MISSING_REFERENCE):
        row = await conn.fetchrow(_INSERT_INVITATION, project_id, data.email, data.role_id, user_id, data.message, token_hash)
    return None if row is None else InvitationResponse(**row)


_REVOKE_PENDING = """
    UPDATE project_invitations SET status = 'revoked'
    WHERE project_id = $1 AND id = $2 AND status = 'pending'
    RETURNING id
"""
_INVITATION_EXISTS = "SELECT EXISTS (SELECT 1 FROM project_invitations WHERE project_id = $1 AND id = $2)"


async def revoke_pending(conn: asyncpg.Connection, project_id: ProjectId, invitation_id: InvitationId) -> bool | None:
    """True if revoked, False if already settled, None if absent from this project."""
    if await conn.fetchval(_REVOKE_PENDING, project_id, invitation_id) is not None:
        return True
    found = await conn.fetchval(_INVITATION_EXISTS, project_id, invitation_id)
    return False if found else None
