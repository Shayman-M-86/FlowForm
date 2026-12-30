"""Integration with live source: copy only the boundary being verified."""

import shutil

import pytest
from flowcheck.project import Project
from flowcheck.semantic.contracts import contract_status
from flowcheck.system import System
from support import REPOSITORY, source_slice

pytestmark = pytest.mark.live_source


def test_live_security_implementations_match_reviewed_contracts(tmp_path):
    paths = (
        "app/api/middleware/authentication.py",
        "app/api/guards/user.py",
        "app/api/guards/machine.py",
        "app/api/guards/permissions/guard.py",
        "app/api/guards/permissions/tokens.py",
        "app/capabilities/jwt.py",
        "app/api/guards/permissions/repository.py",
        "app/integrations/auth0/auth0.py",
        "app/integrations/auth0/errors.py",
    )
    for name in paths:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPOSITORY / name, target)
        parent = target.parent
        while parent != tmp_path:
            (parent / "__init__.py").touch(exist_ok=True)
            parent = parent.parent
    project = Project(tmp_path)
    try:
        rows = contract_status(project)
        assert rows and all(row["status"] == "reviewed" for row in rows), rows
    finally:
        project.close()


@pytest.mark.inferred_types
def test_live_composition_preserves_route_guarantees_and_query_effects(tmp_path):
    # Follow only the factory's local imports. No worker modules, migrations or
    # unrelated files are copied, and no full rule/metrics report is generated.
    source_slice(tmp_path, REPOSITORY, ["app/__init__.py", "app/core/app.py"])
    project = Project(tmp_path)
    try:
        model = System(project)
        survey = model.endpoints["GET /api/v1/projects/{project_id}/surveys/{survey_id}"]
        assert set(model.established(survey)) == {"authenticated", "authorized", "user_authenticated"}
        for operation in ("POST /api/v1/projects", "GET /api/v1/projects", "GET /api/v1/projects/{project_id}", "GET /api/v1/projects/{project_id}/my-permissions"):
            assert set(model.established(model.endpoints[operation])) == {"authenticated", "user_authenticated"}
        listing = model.endpoints["GET /api/v1/projects"]
        assert set(model.effects(listing)) == {"read:projects", "read:project_memberships"}
        members = model.endpoints["GET /api/v1/projects/{project_id}/members"]
        assert set(model.effects(members)) == {"read:project_memberships", "read:users", "read:project_roles"}
        account = model.endpoints["PATCH /api/v1/account/profile"]
        assert "write:users" in model.effects(account)
        assert set(model.effects(model.endpoints["GET /api/v1/health/ready"])) == {"read:database"}
    finally:
        project.close()
