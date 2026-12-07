"""Project and survey roles alike: a name taken in the project is a conflict, and
a new role is answered from what was written, without reading it back."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.features.project_roles import repository as project_repository
from app.features.project_roles import service as project_service
from app.features.project_roles.errors import ProjectRoleNameConflictError
from app.features.project_roles.schemas import CreateRoleRequest, UpdateRoleRequest
from app.features.survey_roles import repository as survey_repository
from app.features.survey_roles import service as survey_service
from app.features.survey_roles.errors import SurveyRoleNameConflictError
from app.features.survey_roles.schemas import CreateSurveyRoleRequest, UpdateSurveyRoleRequest

FEATURES = [
    pytest.param(project_repository, project_service, CreateRoleRequest, UpdateRoleRequest, ProjectRoleNameConflictError, id="project"),
    pytest.param(survey_repository, survey_service, CreateSurveyRoleRequest, UpdateSurveyRoleRequest, SurveyRoleNameConflictError, id="survey"),
]


class Session:
    """An insert that hits ON CONFLICT DO NOTHING, and an update that violates the name constraint."""

    async def scalars(self, statement):
        return SimpleNamespace(one_or_none=lambda: None)

    async def execute(self, statement):
        raise IntegrityError("update", {}, Exception("duplicate key"))


@pytest.mark.parametrize("repository,service,create,update,conflict", FEATURES)
def test_a_taken_name_is_a_conflict_on_create_and_update(repository, service, create, update, conflict):
    with pytest.raises(conflict):
        asyncio.run(repository.create_role(Session(), 1, create(name="Reviewer")))
    with pytest.raises(conflict):
        asyncio.run(repository.update_role(Session(), 1, 3, update(name="Reviewer")))


@pytest.mark.parametrize("repository,service,create,update,conflict", FEATURES)
def test_a_new_role_is_read_from_what_was_written(monkeypatch, transaction, repository, service, create, update, conflict):
    calls = []
    role = SimpleNamespace(id=3, project_id=1, name="Reviewer", description=None, is_system_role=False, created_at=datetime.now(UTC))

    async def create_role(session, project_id, data):
        calls.append("create")
        return role

    async def assign_permissions(session, role_id, names):
        calls.append("assign")

    monkeypatch.setattr(repository, "create_role", create_role)
    monkeypatch.setattr(repository, "assign_permissions", assign_permissions)
    read = asyncio.run(service.create_role(transaction, 1, create(name="Reviewer", permissions=frozenset({"survey:view", "survey:edit"}))))
    assert read.permissions == ["survey:edit", "survey:view"]
    assert calls == ["create", "assign"]
    assert transaction.outcome == "committed"
