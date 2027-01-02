"""Exercise native dependency injection, transactions and grant lookups over HTTP."""

import asyncio
import os

import pytest
from litestar.testing import TestClient

from app.core.app import create_app
from app.database.seed_permissions import seed_permissions
from app.features.projects.errors import SurveyNotFoundError
from app.features.projects.repositories import members
from app.features.projects.schemas import CreateRoleRequest, UpdateRoleRequest
from app.features.projects.services import roles
from app.features.subjects import repository as subjects
from app.features.surveys.errors import RevisionConflictError
from app.features.surveys.repositories import links, publishing
from app.features.surveys.schemas import CreateLinkRequest, CreateVersionRequest, SaveContentRequest
from app.features.surveys.services import versions
from app.models.schema.permissions import PERMISSIONS
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId
from tests.native_db import native_connection
from tests.settings_values import make_settings
from tests.test_respondents_postgres import ANN, BEN, PROJECT, SURVEY
from tests.test_respondents_postgres import database as database

URL = os.environ.get("FLOWFORM_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FLOWFORM_TEST_POSTGRES_URL is not set")


def test_project_team_and_survey_workflow(database, mock_user_auth):
    async def seed():
        async with native_connection() as conn:
            await conn.execute("SELECT setval('projects_id_seq', 100), setval('surveys_id_seq', 100)")
            await conn.executemany("INSERT INTO permissions (name) VALUES ($1)", [(name,) for name in PERMISSIONS.all()])

    asyncio.run(seed())
    headers = {"Authorization": f"Bearer {ANN}"}
    with TestClient(create_app(make_settings(str(URL), str(URL))), raise_server_exceptions=True) as client:

        def request(method, path, body=None):
            response = client.request(method, path, headers=headers, json=body)
            assert response.is_success, response.text
            return response.json()

        project = request("POST", "/api/v1/projects", {"name": "Team", "slug": "team"})
        path = f"/api/v1/projects/{project['id']}"
        assert request("GET", path) == project
        assert request("GET", path + "/members")[0]["is_owner"]
        role = request("POST", path + "/roles", {"name": "Reviewer", "description": "old", "permissions": ["survey:view", "survey:edit"]})
        assert role["permissions"] == ["survey:edit", "survey:view"]
        changed = request("PATCH", path + f"/roles/{role['id']}", {"description": None})
        assert changed == {**role, "description": None}
        assert changed in request("GET", path + "/roles")
        survey = request("POST", path + "/surveys", {"title": "Test", "visibility": "general", "public_slug": "test"})
        assert survey["default_response_store_id"] is not None
        survey_path = path + f"/surveys/{survey['id']}"
        assert request("GET", survey_path) == survey
        assert request("PATCH", survey_path, {"title": "New"})["public_slug"] == "test"
        assert request("PATCH", survey_path, {"visibility": "link_only", "public_slug": None})["public_slug"] is None
        assert client.get(survey_path, headers={"Authorization": f"Bearer {BEN}"}).status_code == 403

        async def join():
            async with native_connection() as conn:
                return await conn.fetchval("INSERT INTO project_memberships (project_id, user_id) VALUES ($1, $2) RETURNING id", project["id"], BEN)

        membership = asyncio.run(join())
        member_path = f"{path}/members/{membership}"
        assert request("PATCH", member_path, {"role_id": role["id"]})["role_id"] == role["id"]
        assert request("PATCH", member_path, {"status": "suspended"})["role_id"] == role["id"]
        assert request("PATCH", member_path, {"role_id": None, "status": "active"})["role_id"] is None
        survey_role = request("POST", path + "/survey-roles", {"name": "Reader", "permissions": ["survey:view"]})
        assert request("GET", path + "/survey-roles") == [survey_role]
        assignment = f"{survey_path}/members/{membership}"
        assert request("PUT", assignment, {"role_id": survey_role["id"]})["user_id"] == str(BEN)
        assert client.get(survey_path, headers={"Authorization": f"Bearer {BEN}"}).status_code == 200
        assert client.delete(assignment, headers=headers).status_code == 204
        assert client.get(survey_path, headers={"Authorization": f"Bearer {BEN}"}).status_code == 403


def test_assignment_conflict_cannot_cross_projects(database):

    async def scenario():
        async with native_connection() as conn:
            member = await conn.fetchval("INSERT INTO project_memberships (project_id, user_id) VALUES ($1, $2) RETURNING id", PROJECT, BEN)
            role = await conn.fetchval("INSERT INTO survey_roles (project_id, name) VALUES ($1, 'Reader') RETURNING id", PROJECT)
            await members.set_role(conn, PROJECT, SURVEY, member, role)
            with pytest.raises(SurveyNotFoundError):
                await members.set_role(conn, ProjectId(999), SURVEY, member, role)
            assert (await members.get_assignment(conn, PROJECT, SURVEY, member)).role_id == role

    asyncio.run(scenario())


def test_participant_patches_and_link_assignment(database):
    async def scenario():
        async with native_connection() as conn, conn.transaction():
            participant = await subjects.insert_participant(conn, PROJECT, {"subject_code": "ann", "name": "Ann", "contact_email": "ann@example.com"})
            updated = await subjects.update_participant(conn, PROJECT, participant.id, {"name": None})
            assert updated is not None and updated.name is None and updated.email == participant.email
            assert await subjects.list_participants(conn, PROJECT, "ANN", 0, 10) == ([updated], 1)
            link = await links.insert_link(conn, PROJECT, SURVEY, CreateLinkRequest(name="Study", assigned_subject_id=participant.id))
            assert link.assigned_subject_email == participant.email
            code = await links.get_code(conn, PROJECT, SURVEY, link.id)
            assert code and len(code) == 22
            emailed = await links.mark_emailed(conn, PROJECT, SURVEY, link.id)
            assert emailed and emailed.code == code and emailed.survey_title
            renamed = await links.update_link(conn, PROJECT, SURVEY, link.id, {"name": "Round two"})
            assert renamed is not None and renamed.assigned_subject_id == participant.id
            assert await links.get_code(conn, PROJECT, SURVEY, link.id) == code
            cleared = await links.update_link(conn, PROJECT, SURVEY, link.id, {"assigned_subject_id": None})
            assert cleared is not None and cleared.assigned_subject_id is None and cleared.assigned_subject_email is None
            general = await links.get_code(conn, PROJECT, SURVEY, link.id)
            assert general and general != code
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"require_authentication": True})
            authenticated = await links.get_code(conn, PROJECT, SURVEY, link.id)
            assert authenticated and authenticated != general
            await links.update_link(conn, PROJECT, SURVEY, link.id, {"require_authentication": True, "assigned_subject_id": None})
            assert await links.get_code(conn, PROJECT, SURVEY, link.id) == authenticated
            assert await subjects.unenrol(conn, PROJECT, participant.id)
            assert await subjects.count_participants(conn, PROJECT, None) == 0
            rows, total = await subjects.list_subjects(conn, PROJECT, "canonical", False, "ann", 0, 10)
            assert total == 1 and rows[0].id == participant.id

    asyncio.run(scenario())


def test_draft_copy_and_archive(database):
    async def scenario():
        async with native_connection() as conn:
            draft = await versions.create_version(conn, ANN, SURVEY, None)
            document = SurveyContent(title="Original", sections=[])
            await versions.save_content(conn, SURVEY, draft.version_number, SaveContentRequest(expected_revision=draft.revision, content=document))
            copy = await versions.create_version(conn, ANN, SURVEY, CreateVersionRequest(copy_from=draft.version_number))
            assert copy.version_number == draft.version_number + 1 and copy.revision == 1
            loaded = await versions.repository.get_version(conn, SURVEY, copy.version_number)
            assert loaded is not None and loaded.content == document
            archived = await versions.archive_version(conn, SURVEY, draft.version_number)
            assert archived.status == "archived"
            assert await versions.list_versions(conn, SURVEY) == [archived, copy]

    asyncio.run(scenario())


def test_competing_drafts_edits_and_publications(database):
    async def create():
        async with native_connection() as conn:
            return await versions.create_version(conn, ANN, SURVEY, None)

    async def save(number, title):
        async with native_connection() as conn:
            request = SaveContentRequest(expected_revision=0, content=SurveyContent(title=title, sections=[]))
            try:
                return await versions.save_content(conn, SURVEY, number, request)
            except RevisionConflictError:
                return None

    async def publish(draft):
        try:
            async with native_connection() as conn, conn.transaction():
                return await publishing.publish(conn, SURVEY, draft, "definitions")
        except RevisionConflictError:
            return None

    async def scenario():
        drafts = await asyncio.gather(*(create() for _ in range(4)))
        assert sorted(d.version_number for d in drafts) == [1, 2, 3, 4]
        edits = await asyncio.gather(save(1, "First"), save(1, "Second"))
        assert sum(edit is not None for edit in edits) == 1
        await save(2, "Other")
        async with native_connection() as conn:
            first = await publishing.get_publication(conn, SURVEY, 1)
            second = await publishing.get_publication(conn, SURVEY, 2)
            results = await asyncio.gather(publish(first), publish(second))
            assert sum(result is not None for result in results) == 1
            current = await versions.list_versions(conn, SURVEY)
            assert sum(v.status == "published" for v in current) == 1
            other = next(v for v in current[:2] if v.status == "draft")
            stale = await publishing.get_publication(conn, SURVEY, other.version_number)
            assert stale is not None
            request = SaveContentRequest(expected_revision=1, content=SurveyContent(title="New", sections=[]))
            await versions.save_content(conn, SURVEY, other.version_number, request)
            assert await publish(stale) is None
            fresh = await publishing.get_publication(conn, SURVEY, other.version_number)
            assert fresh is not None and fresh.previous_id == stale.previous_id
            assert await publish(fresh) is not None
            assert sorted(v.status for v in (await versions.list_versions(conn, SURVEY))[:2]) == ["archived", "published"]
            await versions.archive_version(conn, SURVEY, other.version_number)
            assert await conn.fetchval("SELECT published_version_id FROM surveys WHERE id = $1", SURVEY) is None

    asyncio.run(scenario())


def test_concurrent_role_edits_replace_the_whole_permission_set(database):
    async def replace(role_id, permission):
        async with native_connection() as conn:
            return await roles.update_project_role(conn, PROJECT, role_id, UpdateRoleRequest(permissions=frozenset({permission})))

    async def scenario():
        async with native_connection() as conn:
            await conn.executemany("INSERT INTO permissions (name) VALUES ($1)", [("survey:view",), ("survey:edit",)])
            role = await roles.create_project_role(conn, PROJECT, CreateRoleRequest(name="Reviewer"))
            for _ in range(3):
                await asyncio.gather(replace(role.id, "survey:view"), replace(role.id, "survey:edit"))
                stored = await roles.list_project_roles(conn, PROJECT)
                assert stored[0].permissions in (["survey:view"], ["survey:edit"])

    asyncio.run(scenario())


def test_permission_seed_is_idempotent(database, monkeypatch):
    monkeypatch.setenv("DATABASE_CORE_URL", str(URL))

    async def verify():
        await seed_permissions()
        await seed_permissions()
        async with native_connection() as conn:
            names = await conn.fetch("SELECT name FROM permissions")
            assert sorted(row["name"] for row in names) == sorted(PERMISSIONS.all())

    asyncio.run(verify())
