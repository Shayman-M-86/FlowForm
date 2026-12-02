import asyncio
from uuid import UUID

import pytest
from sqlalchemy import ForeignKeyConstraint, insert
from sqlalchemy.dialects.sqlite.base import SQLiteDDLCompiler
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.guards.permissions.repository import get_grant
from app.models.orm import (
    CoreBase,
    Permission,
    Project,
    ProjectMembership,
    ProjectRole,
    Survey,
    SurveyMembershipRole,
    SurveyRole,
    User,
    project_role_permissions,
    survey_role_permissions,
)
from app.models.schema.types import UserId

# Only the tables the permission query reads; others use PostgreSQL-only server defaults.
TABLES = [
    CoreBase.metadata.tables[name]
    for name in (
        "permissions",
        "users",
        "projects",
        "project_roles",
        "project_role_permissions",
        "project_memberships",
        "surveys",
        "survey_roles",
        "survey_role_permissions",
        "survey_membership_roles",
    )
]

ALICE, BOB, CAROL = "auth0|alice", "auth0|bob", "auth0|carol"
ALICE_ID, BOB_ID, CAROL_ID = (UserId(UUID(int=n)) for n in (1, 2, 3))
PROJECT, OTHER_PROJECT = 1, 2
SURVEY, OTHER_PROJECT_SURVEY = 10, 20


async def seed(session: AsyncSession) -> None:
    permission_ids = {
        "project:edit": 1,
        "survey:view": 2,
        "survey:publish": 3,
    }
    rows = [
        (
            Permission,
            [{"id": id_, "name": name} for name, id_ in permission_ids.items()],
        ),
        (
            User,
            [
                {"id": ALICE_ID, "auth0_user_id": ALICE, "email": "a@x.io"},
                {"id": BOB_ID, "auth0_user_id": BOB, "email": "b@x.io"},
                {"id": CAROL_ID, "auth0_user_id": CAROL, "email": "c@x.io"},
            ],
        ),
        (
            Project,
            [
                {"id": PROJECT, "name": "P", "slug": "p"},
                {"id": OTHER_PROJECT, "name": "O", "slug": "o"},
            ],
        ),
        (ProjectRole, [{"id": 1, "project_id": PROJECT, "name": "Editor"}]),
        (SurveyRole, [{"id": 1, "project_id": PROJECT, "name": "Publisher"}]),
        (
            Survey,
            [
                {"id": SURVEY, "project_id": PROJECT, "title": "S"},
                {"id": OTHER_PROJECT_SURVEY, "project_id": OTHER_PROJECT, "title": "T"},
            ],
        ),
        (
            ProjectMembership,
            [
                # Alice: active editor with a survey role. Bob: suspended.
                {"id": 1, "user_id": ALICE_ID, "project_id": PROJECT, "role_id": 1},
                {
                    "id": 2,
                    "user_id": BOB_ID,
                    "project_id": PROJECT,
                    "role_id": 1,
                    "status": "suspended",
                },
            ],
        ),
        (
            SurveyMembershipRole,
            [
                {
                    "project_id": PROJECT,
                    "survey_id": SURVEY,
                    "membership_id": 1,
                    "role_id": 1,
                }
            ],
        ),
    ]
    for model, values in rows:
        await session.execute(insert(model), values)
    await session.execute(
        insert(project_role_permissions),
        [
            {"role_id": 1, "permission_id": permission_ids["project:edit"]},
            {"role_id": 1, "permission_id": permission_ids["survey:view"]},
        ],
    )
    await session.execute(
        insert(survey_role_permissions),
        [{"role_id": 1, "permission_id": permission_ids["survey:publish"]}],
    )


def sqlite_ondelete(compiler: SQLiteDDLCompiler, constraint: ForeignKeyConstraint) -> str:
    """Drop PostgreSQL's column list ("SET NULL (role_id)"), which SQLite cannot parse."""
    return " ON DELETE " + str(constraint.ondelete).partition(" (")[0]


@pytest.fixture
def run_with_session(monkeypatch):
    # SQLite here does not enforce foreign keys, so only the DDL needs to parse.
    monkeypatch.setattr(SQLiteDDLCompiler, "define_constraint_ondelete_cascade", sqlite_ondelete)

    def run(check):
        async def main():
            engine = create_async_engine("sqlite+aiosqlite:///:memory:")
            async with engine.begin() as connection:
                await connection.run_sync(CoreBase.metadata.create_all, tables=TABLES)
            async with async_sessionmaker(engine)() as session:
                await seed(session)
                await check(session)
            await engine.dispose()

        asyncio.run(main())

    return run


def test_project_grant_comes_from_the_project_role(run_with_session):
    async def check(session):
        grant = await get_grant(session, ALICE_ID, PROJECT, None)
        assert grant is not None
        assert grant.user_id == ALICE_ID
        assert (grant.project_id, grant.survey_id) == (PROJECT, None)
        assert grant.permissions == {"project:edit", "survey:view"}

    run_with_session(check)


def test_survey_grant_adds_the_survey_role(run_with_session):
    async def check(session):
        grant = await get_grant(session, ALICE_ID, PROJECT, SURVEY)
        assert grant is not None
        assert grant.survey_id == SURVEY
        assert grant.permissions == {"project:edit", "survey:view", "survey:publish"}

    run_with_session(check)


@pytest.mark.parametrize(
    ("user_id", "project_id", "survey_id"),
    [
        (ALICE_ID, PROJECT, OTHER_PROJECT_SURVEY),  # survey belongs to another project
        (ALICE_ID, OTHER_PROJECT, None),  # not a member
        (BOB_ID, PROJECT, None),  # suspended membership
        (CAROL_ID, PROJECT, None),  # user with no membership
        (UserId(UUID(int=99)), PROJECT, None),  # no such user
    ],
)
def test_no_grant(run_with_session, user_id, project_id, survey_id):
    async def check(session):
        assert await get_grant(session, user_id, project_id, survey_id) is None

    run_with_session(check)
