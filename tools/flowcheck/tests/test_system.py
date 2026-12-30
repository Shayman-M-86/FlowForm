"""The system model (system.py) and its declarations (system.toml)."""

import pytest

pytest.importorskip("flowcheck")

from flowcheck.project import Project  # noqa: E402
from flowcheck.system import System, load, route_key  # noqa: E402
from support import system_repository  # noqa: E402

SURVEY = "GET /api/v1/projects/{project_id}/surveys/{survey_id}"


@pytest.fixture(scope="module")
def model():
    project = Project(system_repository())
    yield System(project)
    project.close()


def test_route_keys_drop_converters():
    assert route_key("get", "/api/v1/projects/{project_id:int}/surveys/{survey_id:int}") == SURVEY


def test_endpoints_carry_entries_identities_and_responses(model):
    endpoint = model.endpoints[SURVEY]
    assert endpoint.handler == "app.features.surveys.routes.get_survey"
    assert any(entry.endswith("require_permission") for entry in endpoint.entries)
    assert [(item.name, item.identity) for item in endpoint.parameters] == [("project_id", "ProjectId"), ("survey_id", "SurveyId")]
    assert [(path, item.identity) for path, item, _ in model.exposure(endpoint)] == [("id", "SurveyId"), ("project_id", "ProjectId")]


def test_tables_have_stores_and_identity_columns(model):
    surveys = next(table for table in model.tables.values() if table.name == "surveys")
    assert surveys.store == "core"
    columns = {column.name: column.identity for column in surveys.columns}
    assert columns["id"] == "SurveyId" and columns["created_by_user_id"] == "UserId"


def test_guarantees_are_established_by_entry_points(model):
    established = model.established(model.endpoints[SURVEY])
    assert set(established) == {"authenticated", "authorized", "user_authenticated"}


@pytest.mark.parametrize("operation", ["POST /api/v1/projects", "GET /api/v1/projects", "GET /api/v1/projects/{project_id}", "GET /api/v1/projects/{project_id}/my-permissions"])
def test_project_routes_require_user_identity(model, operation):
    established = model.established(model.endpoints[operation])
    assert set(established) == {"authenticated", "user_authenticated"}


def test_listing_projects_is_a_read(model):
    effects = model.effects(model.endpoints["GET /api/v1/projects"])
    assert set(effects) == {"read:projects", "read:project_memberships"}


def test_a_statement_built_by_an_app_function_reads_the_tables_it_names(model):
    # list_members executes members(project_id).order_by(...): members() joins
    # users and project_roles, which the executed expression never names.
    effects = model.effects(model.endpoints["GET /api/v1/projects/{project_id}/members"])
    assert set(effects) == {"read:project_memberships", "read:users", "read:project_roles"}


def test_a_write_assembled_from_data_modifying_ctes_is_a_write(model):
    # insert_invitation executes select(facts, inserted): the insert is a CTE
    # built by insert_allowed() and held in a local name, as is facts' read.
    sent = model.effects(model.endpoints["POST /api/v1/projects/{project_id}/invitations"])
    assert set(sent) == {"read:projects", "read:project_memberships", "write:project_invitations"}
    # revoke_pending executes select(exists(select(revoked.c.id))) over an update CTE.
    revoked = model.effects(model.endpoints["DELETE /api/v1/projects/{project_id}/invitations/{invitation_id}"])
    assert set(revoked) == {"write:project_invitations"}


def test_a_read_through_a_module_level_column_list_reads_its_tables(model):
    # list_pending executes select(*COLUMNS): COLUMNS correlates users.
    listed = model.effects(model.endpoints["GET /api/v1/projects/{project_id}/invitations"])
    assert set(listed) == {"read:project_invitations", "read:users"}


def test_effects_and_lifecycle(model):
    assert set(model.effects(model.endpoints["GET /api/v1/health/ready"])) == {"read:database"}
    uses = model.uses_of("SurveyId")
    assert SURVEY in uses["consumed by"] and "core.surveys.id" in uses["stored in"]


def test_declarations_reject_unknown_names():
    with pytest.raises(ValueError, match="unknown guarantee"):
        load('[operations."GET /x"]\nrequires = ["nobody"]\n')
    with pytest.raises(ValueError, match="lifetime"):
        load('[guarantees.g]\nlifetime = "forever"\n')


def test_relationship_loads_read_their_tables(model):
    reached = {table.name for table in model.relationship_tables("app.models.orm.project.ProjectRole", "permissions")}
    assert reached == {"permissions", "project_role_permissions"}  # the target and its secondary table
