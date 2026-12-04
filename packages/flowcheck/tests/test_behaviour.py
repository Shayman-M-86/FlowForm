"""The request-failure pipeline (failures.py) and behaviour complexity (behaviour.py)."""

from types import SimpleNamespace

import pytest
from astroid import extract_node

pytest.importorskip("flowcheck")

from flowcheck import architecture as a  # noqa: E402
from flowcheck import codemetrics, explain  # noqa: E402
from flowcheck.behaviour import paths  # noqa: E402
from flowcheck.cfg import build  # noqa: E402
from flowcheck.cli import report  # noqa: E402
from flowcheck.failures import Pipeline  # noqa: E402
from flowcheck.flows import Flows  # noqa: E402
from flowcheck.hotspots import LIMITS, SHARED_LAYERS, exempt, grade, settings, unlimited  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.semantic import contracts  # noqa: E402
from flowcheck.structure import profile, region  # noqa: E402
from support import frozen_repository  # noqa: E402
from test_flowcheck import REPOSITORY  # noqa: E402

ERRORS = "app.api.errors"


@pytest.fixture(scope="module")
def pipeline():
    project = Project(frozen_repository())
    yield Pipeline(project, Flows(project))
    project.close()


def test_registrations_are_traced_through_builders(pipeline):
    found = {(p.function, p.mechanism) for p in pipeline.participants}
    assert found == {
        (f"{ERRORS}.application_error", "problem map"),
        (f"{ERRORS}.unexpected_error", "handler"),
        (f"{ERRORS}.log_exception", "logging hook"),
    }


def test_each_participant_knows_where_the_exception_is(pipeline):
    exception = {p.function: [e.kind for e in p.exception] for p in pipeline.participants}
    assert exception[f"{ERRORS}.application_error"] == ["parameter"]
    assert exception[f"{ERRORS}.log_exception"] == ["call"]  # sys.exception()


def test_dispatched_types_include_registered_keys(pipeline):
    assert {
        "app.core.errors.ApplicationError",
        "litestar.exceptions.HTTPException",
    } <= pipeline.dispatched


def test_complexity_scores_behaviours_and_functions():
    result, code = report(frozen_repository(), "complexity", "HEAD", [])
    assert code == 0
    behaviours = {row["behaviour"]: row for row in result["behaviours"]}
    failure = behaviours["failure: a raised exception"]
    assert failure["mechanisms"] == 3
    assert f"{ERRORS}.response_for" in failure["runs"]
    assert failure["findings"] >= 1
    startup = behaviours["startup: app.core.app.create_app"]
    assert startup["functions"] > failure["functions"]
    scores = [row["score"] for row in result["behaviours"]]
    assert scores == sorted(scores, reverse=True)
    reach = {row["function"]: row for row in result["functions"]}
    assert reach["app.core.app.create_app"]["functions"] == startup["functions"]


SURVEY_ROUTE = "GET /projects/{project_id:int}/surveys/{survey_id:int}"


def test_reviewed_contracts_count_as_one_unit_each():
    result, _ = report(REPOSITORY, "complexity", "HEAD", [])
    survey = next(row for row in result["behaviours"] if row["behaviour"] == SURVEY_ROUTE)
    assert survey["contracts"] == ["authentication", "permission guard"]
    # Middleware, guard (factory and call: one hand-off) and handler.
    assert survey["mechanisms"] == 3
    # The route's own code; the guard's and middleware's internals are not run here.
    assert all(name.startswith("app.features.surveys.") for name in survey["runs"])
    assert survey["functions"] == len(survey["runs"]) + 2
    # Still measured where it lives.
    reach = {row["function"]: row for row in result["functions"]}
    assert reach["app.api.guards.permissions.guard.PermissionGuard.__call__"]["cognitive"] > survey["cognitive"]


def test_a_changed_contract_counts_in_full(monkeypatch):
    monkeypatch.setitem(contracts.SECURITY_CONTRACTS, a.GET_GRANT, "0" * 64)
    result, _ = report(REPOSITORY, "complexity", "HEAD", [])
    survey = next(row for row in result["behaviours"] if row["behaviour"] == SURVEY_ROUTE)
    # One changed symbol withdraws the whole permission-guard unit: what the
    # route reaches of it counts as its own code again (the guard's call is no
    # longer modelled as an entry point either; FF-R5 reports the lost guarantee).
    assert survey["contracts"] == ["authentication"]
    assert a.GUARD_ENTRY in survey["runs"]


def test_structural_profile_of_the_database_probe():
    project = Project(frozen_repository())
    try:
        shape = profile(project.functions["app.features.health.service.check_databases"])
    finally:
        project.close()
    assert shape.densest == ("loop", "try", "context", "async context")
    assert (shape.depth, shape.path_kinds, shape.contexts) == (4, 4, 3)
    assert shape.exceptions == 3  # try, handler, raise ... from
    assert shape.suspensions == 2  # async with, await
    assert shape.entropy == 2.0  # four different mechanisms on one path


def test_elif_chains_and_nested_ifs_are_one_mechanism():
    function = extract_node("""
    def decide(a, b):
        if a:
            if b:
                return 1
        elif b:
            return 2
        else:
            return 3
    """)
    shape = profile(function)
    assert (shape.depth, shape.kinds, shape.path_kinds, shape.transitions) == (
        2,
        1,
        1,
        0,
    )
    assert shape.entropy == 0.0


def test_region_finds_where_complexity_concentrates():
    function = extract_node("""
    async def probe(items, sessions, lock):
        total = 0
        names = []
        for item in items:
            names.append(item)
        total = len(names)
        for session in sessions:
            try:
                with lock:
                    async with session.begin():
                        await session.execute(getattr(session, "query"))
            except OSError as error:
                raise RuntimeError() from error
        summary = str(total)
        label = summary.upper()
        return label
    """)
    found = region(function)
    # Inside the stacked loop (lines 8-14), not among the plain statements.
    assert found is not None
    assert 8 <= found.start <= found.end <= 14
    assert 0 < found.share < 1
    assert region(extract_node("def tiny():\n    return 1")) is None


def test_grading_marks_over_and_near_limits():
    graded = grade({"a": 10, "b": 8, "c": 1}, {"a": 10, "b": 10, "c": 10})
    assert graded == {"over": ["a"], "near": ["b"], "load": 1.9}


def test_hotspot_limits_can_be_configured(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.flowcheck.hotspots]\ncategories = 2\nfunctions = { cognitive = 4 }\n")
    limits, categories = settings(SimpleNamespace(root=tmp_path))
    assert categories == 2
    assert limits["functions"]["cognitive"] == 4
    assert limits["functions"]["lines"] == LIMITS["functions"]["lines"]
    assert limits["files"] == LIMITS["files"]


def test_hotspots_command_combines_every_measurement():
    result, code = report(frozen_repository(), "hotspots", "HEAD", [])
    assert code == 0
    functions = {row["name"]: row for row in result["functions"]}
    root = functions["app.core.app.create_app"]
    assert "fan_out" in root["over"]  # the composition root calls into every layer
    probe = functions["app.features.health.service.check_databases"]
    assert "shape" in probe["over"]
    # The probe's stacked loop in fixtures/frozen/health_service.py.
    assert (probe["region"]["start"], probe["region"]["end"]) == (15, 23)
    assert set(probe["metrics"]) == set(result["limits"]["functions"])
    files = {row["name"]: row for row in result["files"]}
    assert files["app/models/schema/types.py"]["metrics"]["consumers"] >= 10
    loads = [(len(row["over"]), row["load"]) for row in result["functions"]]
    assert loads == sorted(loads, reverse=True)


def test_unknown_hotspot_settings_are_rejected(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.flowcheck.hotspots]\nfunctions = { cognitiv = 4 }\n")
    with pytest.raises(ValueError, match="cognitiv"):
        settings(SimpleNamespace(root=tmp_path))


def test_hotspot_explanations_say_what_a_measurement_is_made_of():
    result, _ = report(REPOSITORY, "hotspots", "HEAD", [])
    functions = {row["name"]: row for row in result["functions"]}
    grant = functions["app.api.guards.permissions.repository.get_grant"]
    # Inputs stop at the function: callers' arguments and column declarations are not counted.
    assert grant["metrics"]["inputs"] < 30
    text = grant["explanations"]["inputs"]
    assert "4 parameters (project_id, session, survey_id, user_id)" in text
    assert "ProjectMembership.{project_id, status, user_id}" in text
    # Methods are named with their class in explanations.
    assert explain.label("app.api.guards.permissions.guard.PermissionGuard.__init__") == "PermissionGuard.__init__"
    assert explain.label("app.api.errors.log_failure") == "log_failure"


def test_maintainability_is_graded_lower_is_worse():
    assert grade({"maintainability": 15}, {"maintainability": 20})["over"] == ["maintainability"]
    assert grade({"maintainability": 25}, {"maintainability": 20})["near"] == ["maintainability"]
    assert grade({"maintainability": 80}, {"maintainability": 20}) == {"over": [], "near": [], "load": 0.25}


def test_visual_studio_metrics():
    project = Project(REPOSITORY)
    try:
        found = codemetrics.maintainability(project, project.functions["app.core.app.create_app"])
        assert 0 < found.index <= 100 and found.lines > 0
        depth, chain = codemetrics.depth(project, "app.features.health.errors.DatabaseUnavailableError")
        assert depth == 3 and chain[-1].endswith("Exception")
        coupled = codemetrics.coupled(project, project.classes["app.api.middleware.authentication.Auth0AuthenticationMiddleware"])
        assert "app.core.settings.Settings" in coupled
        assert not any(name.startswith("typing.") for name in coupled)
    finally:
        project.close()


def test_paths_count_branches_and_raises_not_every_exception():
    straight = extract_node("""
    async def probe(session, items):
        await session.flush()
        for item in items:
            await session.add(item)
        return items
    """)
    deciding = extract_node("""
    def probe(project):
        if project is None:
            raise LookupError()
        if project.archived:
            return "archived"
        return "open"
    """)
    assert paths(build(straight)) == 1  # calls may raise, the loop repeats: still one way through
    assert paths(build(deciding)) == 3


def test_route_reading_measures_ignore_hand_offs():
    result, _ = report(REPOSITORY, "hotspots", "HEAD", [])
    rows = {row["name"]: row for row in result["behaviours"]}
    create = rows["POST /projects"]
    # route -> service -> repository: the route only hands off, so 2 working hops.
    assert create["metrics"]["indirection"] == 2
    assert create["metrics"]["writes"] == 5 and "projects" in create["writes_detail"]
    assert "functions" not in result["limits"]["behaviours"]  # shown, not graded
    assert not create["over"]


def test_unlimited_measurements_are_measured_but_not_graded(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[tool.flowcheck.hotspots.unlimited]\n"app/models/schema/*.py" = ["consumers"]\n')
    patterns = unlimited(SimpleNamespace(root=tmp_path))
    assert exempt("app/models/schema/enums.py", patterns) == {"consumers"}
    assert exempt("app/features/projects/repository.py", patterns) == set()
    (tmp_path / "pyproject.toml").write_text('[tool.flowcheck.hotspots.unlimited]\n"app/x.py" = ["consumer"]\n')
    with pytest.raises(ValueError, match="unlimited"):
        settings(SimpleNamespace(root=tmp_path))


def test_shared_layers_are_listed_but_not_counted_as_domains():
    result, _ = report(REPOSITORY, "hotspots", "HEAD", [])
    for row in result["behaviours"]:
        owned = [domain for domain in row.get("domains_detail", []) if domain not in SHARED_LAYERS]
        assert row["metrics"]["domains"] == len(owned), row["name"]
    assert "app/repositories" in SHARED_LAYERS and "app/features" not in SHARED_LAYERS
