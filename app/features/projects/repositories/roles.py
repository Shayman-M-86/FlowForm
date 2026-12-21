"""Project role and survey role queries, each scoped to the role's project. A
survey role is defined by the project and granted on individual surveys."""

from collections.abc import Collection, Sequence

from sqlalchemy import BigInteger, bindparam, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database.integrity import constraint_errors
from app.features.projects.errors import PermissionCatalogueIncompleteError, ProjectRoleNameConflictError, SurveyRoleNameConflictError
from app.features.projects.schemas import CreateRoleRequest, CreateSurveyRoleRequest, UpdateRoleRequest, UpdateSurveyRoleRequest
from app.models.orm import Permission, ProjectRole, SurveyRole, project_role_permissions, survey_role_permissions
from app.models.schema.enums import PermissionName, SurveyPermission
from app.models.schema.types import ProjectId, ProjectRoleId, SurveyRoleId

ROLE_CONSTRAINTS = {
    "uq_project_roles_project_name": ProjectRoleNameConflictError,
    "uq_survey_roles_project_id_name": SurveyRoleNameConflictError,
}

# The role and each permission named, for a role's permission rows.
NAMED_PERMISSIONS = select(bindparam("role_id", type_=BigInteger), Permission.id).where(Permission.name.in_(bindparam("names", expanding=True)))

# ── Project roles ──────────────────────────────────────────────────────────────

_LIST_PROJECT_ROLES = (
    select(ProjectRole)
    .options(selectinload(ProjectRole.permissions))
    .where(ProjectRole.project_id == bindparam("project_id"))
    .order_by(ProjectRole.created_at, ProjectRole.id)
)


async def list_project_roles(session: AsyncSession, project_id: ProjectId) -> Sequence[ProjectRole]:
    return (await session.scalars(_LIST_PROJECT_ROLES, {"project_id": project_id})).all()


_READ_PROJECT_ROLE = (
    select(ProjectRole)
    .options(selectinload(ProjectRole.permissions))
    .where(ProjectRole.project_id == bindparam("project_id"), ProjectRole.id == bindparam("role_id"))
    .execution_options(populate_existing=True)
)


async def read_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> ProjectRole:
    """The role as it now is in this transaction, replacing any copy loaded earlier."""
    return (await session.scalars(_READ_PROJECT_ROLE, {"project_id": project_id, "role_id": role_id})).one()


_IS_SYSTEM_ROLE = select(ProjectRole.is_system_role).where(ProjectRole.project_id == bindparam("project_id"), ProjectRole.id == bindparam("role_id"))


async def is_system_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> bool | None:
    """Whether the role is a system role, or None when the project has no such
    role. It never changes, so it is read without a lock."""
    return await session.scalar(_IS_SYSTEM_ROLE, {"project_id": project_id, "role_id": role_id})


_LOCK_PROJECT_ROLE = _IS_SYSTEM_ROLE.with_for_update()


async def lock_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> bool | None:
    """Lock the role until the transaction ends, so concurrent replacements of
    its permissions take turns (a permissions-only update writes no role
    column). Whether it is a system role, or None when the project has no such role."""
    return await session.scalar(_LOCK_PROJECT_ROLE, {"project_id": project_id, "role_id": role_id})


_CREATE_PROJECT_ROLE = (
    insert(ProjectRole)
    .values(project_id=bindparam("project_id"), name=bindparam("name"), description=bindparam("description"))
    .returning(ProjectRole)
    .execution_options(dml_strategy="orm")
)


async def create_project_role(session: AsyncSession, project_id: ProjectId, data: CreateRoleRequest) -> ProjectRole:
    with constraint_errors(ROLE_CONSTRAINTS):
        return (await session.scalars(_CREATE_PROJECT_ROLE, {"project_id": project_id, "name": data.name, "description": data.description})).one()


# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
# ``project_id`` names a project_roles column, so the project is ``where_project_id``.
_UPDATE_PROJECT_ROLE = (
    update(ProjectRole)
    .where(ProjectRole.project_id == bindparam("where_project_id"), ProjectRole.id == bindparam("role_id"))
    .execution_options(synchronize_session=False)
)


async def update_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId, data: UpdateRoleRequest) -> None:
    """Change the role's own columns."""
    columns = data.model_dump(exclude_unset=True, exclude={"permissions"})
    if not columns:
        return
    with constraint_errors(ROLE_CONSTRAINTS):
        # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
        await session.execute(_UPDATE_PROJECT_ROLE.values(columns), {"where_project_id": project_id, "role_id": role_id})


_ASSIGN_PROJECT_PERMISSIONS = (
    insert(project_role_permissions).from_select(["role_id", "permission_id"], NAMED_PERMISSIONS).returning(project_role_permissions.c.permission_id)
)


async def assign_project_permissions(session: AsyncSession, role_id: ProjectRoleId, names: Collection[PermissionName]) -> None:
    assigned = await session.scalars(_ASSIGN_PROJECT_PERMISSIONS, {"role_id": role_id, "names": list(names)})
    if len(assigned.all()) != len(names):
        raise PermissionCatalogueIncompleteError


_CLEAR_PROJECT_PERMISSIONS = delete(project_role_permissions).where(project_role_permissions.c.role_id == bindparam("role_id"))


async def clear_project_permissions(session: AsyncSession, role_id: ProjectRoleId) -> None:
    await session.execute(_CLEAR_PROJECT_PERMISSIONS, {"role_id": role_id})


_DELETE_PROJECT_ROLE = (
    delete(ProjectRole)
    .where(ProjectRole.project_id == bindparam("project_id"), ProjectRole.id == bindparam("role_id"))
    .returning(ProjectRole.id)
    .execution_options(synchronize_session=False)
)


async def delete_project_role(session: AsyncSession, project_id: ProjectId, role_id: ProjectRoleId) -> bool:
    """Whether the project had the role. Members holding it keep their
    membership without a role."""
    deleted = await session.scalar(_DELETE_PROJECT_ROLE, {"project_id": project_id, "role_id": role_id})
    return deleted is not None


# ── Survey roles ───────────────────────────────────────────────────────────────

_LIST_SURVEY_ROLES = (
    select(SurveyRole)
    .options(selectinload(SurveyRole.permissions))
    .where(SurveyRole.project_id == bindparam("project_id"))
    .order_by(SurveyRole.created_at, SurveyRole.id)
)


async def list_survey_roles(session: AsyncSession, project_id: ProjectId) -> Sequence[SurveyRole]:
    return (await session.scalars(_LIST_SURVEY_ROLES, {"project_id": project_id})).all()


_READ_SURVEY_ROLE = (
    select(SurveyRole)
    .options(selectinload(SurveyRole.permissions))
    .where(SurveyRole.project_id == bindparam("project_id"), SurveyRole.id == bindparam("role_id"))
    .execution_options(populate_existing=True)
)


async def read_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> SurveyRole:
    """The role as it now is in this transaction, replacing any copy loaded earlier."""
    return (await session.scalars(_READ_SURVEY_ROLE, {"project_id": project_id, "role_id": role_id})).one()


_LOCK_SURVEY_ROLE = (
    select(SurveyRole.id).where(SurveyRole.project_id == bindparam("project_id"), SurveyRole.id == bindparam("role_id")).with_for_update()
)


async def lock_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> SurveyRoleId | None:
    """Lock the role until the transaction ends; None when the project has no such role."""
    return await session.scalar(_LOCK_SURVEY_ROLE, {"project_id": project_id, "role_id": role_id})


_CREATE_SURVEY_ROLE = (
    insert(SurveyRole)
    .values(project_id=bindparam("project_id"), name=bindparam("name"), description=bindparam("description"))
    .returning(SurveyRole)
    .execution_options(dml_strategy="orm")
)


async def create_survey_role(session: AsyncSession, project_id: ProjectId, data: CreateSurveyRoleRequest) -> SurveyRole:
    with constraint_errors(ROLE_CONSTRAINTS):
        return (await session.scalars(_CREATE_SURVEY_ROLE, {"project_id": project_id, "name": data.name, "description": data.description})).one()


# Dynamic: a partial update sets only the columns the request gives, so ``.values()`` is added per call.
# ``project_id`` names a survey_roles column, so the project is ``where_project_id``.
_UPDATE_SURVEY_ROLE = (
    update(SurveyRole)
    .where(SurveyRole.project_id == bindparam("where_project_id"), SurveyRole.id == bindparam("role_id"))
    .execution_options(synchronize_session=False)
)


async def update_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId, data: UpdateSurveyRoleRequest) -> None:
    """Change the role's own columns."""
    columns = data.model_dump(exclude_unset=True, exclude={"permissions"})
    if not columns:
        return
    with constraint_errors(ROLE_CONSTRAINTS):
        # flowcheck: ignore[FF-N-002] partial update: the SET clause holds only the columns the request gives
        await session.execute(_UPDATE_SURVEY_ROLE.values(columns), {"where_project_id": project_id, "role_id": role_id})


_ASSIGN_SURVEY_PERMISSIONS = (
    insert(survey_role_permissions).from_select(["role_id", "permission_id"], NAMED_PERMISSIONS).returning(survey_role_permissions.c.permission_id)
)


async def assign_survey_permissions(session: AsyncSession, role_id: SurveyRoleId, names: Collection[SurveyPermission]) -> None:
    assigned = await session.scalars(_ASSIGN_SURVEY_PERMISSIONS, {"role_id": role_id, "names": list(names)})
    if len(assigned.all()) != len(names):
        raise PermissionCatalogueIncompleteError


_CLEAR_SURVEY_PERMISSIONS = delete(survey_role_permissions).where(survey_role_permissions.c.role_id == bindparam("role_id"))


async def clear_survey_permissions(session: AsyncSession, role_id: SurveyRoleId) -> None:
    await session.execute(_CLEAR_SURVEY_PERMISSIONS, {"role_id": role_id})


_DELETE_SURVEY_ROLE = (
    delete(SurveyRole)
    .where(SurveyRole.project_id == bindparam("project_id"), SurveyRole.id == bindparam("role_id"))
    .returning(SurveyRole.id)
    .execution_options(synchronize_session=False)
)


async def delete_survey_role(session: AsyncSession, project_id: ProjectId, role_id: SurveyRoleId) -> bool:
    """Whether the project had the role. Assignments of the role to members go with it."""
    deleted = await session.scalar(_DELETE_SURVEY_ROLE, {"project_id": project_id, "role_id": role_id})
    return deleted is not None
