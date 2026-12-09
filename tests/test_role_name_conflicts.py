"""Project and survey roles alike: a name taken in the project is a conflict, and
a new role is answered from what was written, without reading it back."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.features.projects.errors import ProjectRoleNameConflictError, SurveyRoleNameConflictError
from app.features.projects.repositories import roles as repository
from app.features.projects.schemas import CreateRoleRequest, CreateSurveyRoleRequest, UpdateRoleRequest, UpdateSurveyRoleRequest
from app.features.projects.services import roles as service

FEATURES = [
    pytest.param("project", CreateRoleRequest, UpdateRoleRequest, ProjectRoleNameConflictError, id="project"),
    pytest.param("survey", CreateSurveyRoleRequest, UpdateSurveyRoleRequest, SurveyRoleNameConflictError, id="survey"),
]


class Session:
    """An insert that hits ON CONFLICT DO NOTHING, and an update that violates the name constraint."""

    async def scalars(self, statement):
        return SimpleNamespace(one_or_none=lambda: None)

    async def execute(self, statement):
        raise IntegrityError("update", {}, Exception("duplicate key"))


@pytest.mark.parametrize("kind,create,update,conflict", FEATURES)
def test_a_taken_name_is_a_conflict_on_create_and_update(kind, create, update, conflict):
    with pytest.raises(conflict):
        asyncio.run(getattr(repository, f"create_{kind}_role")(Session(), 1, create(name="Reviewer")))
    with pytest.raises(conflict):
        asyncio.run(getattr(repository, f"update_{kind}_role")(Session(), 1, 3, update(name="Reviewer")))


@pytest.mark.parametrize("kind,create,update,conflict", FEATURES)
def test_a_new_role_is_read_from_what_was_written(monkeypatch, transaction, kind, create, update, conflict):
    calls = []
    role = SimpleNamespace(id=3, project_id=1, name="Reviewer", description=None, is_system_role=False, created_at=datetime.now(UTC))

    async def create_role(session, project_id, data):
        calls.append("create")
        return role

    async def assign_permissions(session, role_id, names):
        calls.append("assign")

    monkeypatch.setattr(repository, f"create_{kind}_role", create_role)
    monkeypatch.setattr(repository, f"assign_{kind}_permissions", assign_permissions)
    read = asyncio.run(
        getattr(service, f"create_{kind}_role")(transaction, 1, create(name="Reviewer", permissions=frozenset({"survey:view", "survey:edit"})))
    )
    assert read.permissions == ["survey:edit", "survey:view"]
    assert calls == ["create", "assign"]
    assert transaction.outcome == "committed"
