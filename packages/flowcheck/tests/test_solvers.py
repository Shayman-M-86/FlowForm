"""The Litestar failure model with Z3 (failure_model.py, symbolic.py), equality
saturation (egraph.py) and provenance-graph similarity (similarity.py)."""

import pytest
import z3
from astroid import extract_node

pytest.importorskip("flowcheck")

from flowcheck import egraph, similarity  # noqa: E402
from flowcheck.cli import report  # noqa: E402
from flowcheck.failure_model import Model, counterexample, decisions, setup  # noqa: E402
from flowcheck.failures import Pipeline  # noqa: E402
from flowcheck.flows import Flows  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.symbolic import OTHER, as_int  # noqa: E402
from support import frozen_repository  # noqa: E402

ERRORS = "app.api.errors"
CORE = "app.core.errors"
HTTP = "litestar.exceptions.http_exceptions"


@pytest.fixture(scope="module")
def project():
    project = Project(frozen_repository())
    yield project
    project.close()


@pytest.fixture(scope="module")
def model(project):
    return Model(project, Pipeline(project, Flows(project)))


def test_litestar_dispatch_is_modelled_from_the_registrations(model):
    routes = {cls: model.route(model.universe[cls]) for cls in (f"{CORE}.NotFoundError", OTHER, f"{HTTP}.NotFoundException")}
    assert routes[f"{CORE}.NotFoundError"].function == f"{ERRORS}.application_error"
    assert routes[OTHER].function == f"{ERRORS}.unexpected_error"
    assert routes[f"{HTTP}.NotFoundException"].mechanism == "problem details"


def test_every_callback_is_solved_and_responses_follow_the_table(model):
    analyses = {analysis.participant.function: analysis for analysis in model.analyses}
    assert all(analysis.complete for analysis in analyses.values()), [a.unsupported for a in analyses.values()]
    hook = analyses[f"{ERRORS}.log_exception"]
    assert hook.responses[f"{CORE}.NotFoundError"] == 404
    assert hook.responses[f"{CORE}.UnavailableError"] == 503
    assert hook.responses[OTHER] == 500
    assert len(hook.reached) == len(model.universe)  # the hook sees every exception


def test_z3_proves_the_hook_logs_exactly_the_server_errors(model):
    hook = next(a for a in model.analyses if a.participant.mechanism == "logging hook")
    for cls in hook.reached:
        outcomes = hook.outcomes[cls.qname]
        logged = z3.Or(z3.BoolVal(False), *(o.cond for o in outcomes if o.logs))
        server = as_int(hook.responses[cls.qname]) >= 500
        assert counterexample(cls, model.status, server != logged) is None, cls.qname


def test_equality_saturation_finds_simpler_forms(project):
    function = extract_node("""
    def probe(values, flag):
        first = (len(values), sum(values))[0]
        same = len(values) if flag else len(values)
        return first, same, not not (flag == 1)
    """)
    found = egraph.Function(project, function, lambda _: False)
    forms = {expression.as_string(): form for expression, _, _, form in found.simpler()}
    assert forms["(len(values), sum(values))[0]"] == "len(values)"
    assert forms["len(values) if flag else len(values)"] == "len(values)"
    assert found.overhead() >= 4  # len(values) is computed three times


def test_fingerprints_cover_the_app_without_false_duplicates(project):
    flows = Flows(project)
    prints = similarity.fingerprints(project, flows)
    assert prints and all(item.size >= similarity.SLICE for item in prints)
    assert not similarity.duplicates(project, flows)  # the app has no duplicated logic


def test_one_exception_class_is_decided_on_four_times(model):
    path = [(d.where, d.within) for d in decisions(model, model.universe[f"{CORE}.NotFoundError"])]
    assert path[0] == ("Litestar", "")
    assert (f"{ERRORS}.response_for", f"{ERRORS}.application_error") in path
    assert (f"{ERRORS}.response_for", f"{ERRORS}.log_exception") in path
    assert len(path) == 4
    assert {f"{ERRORS}.RESPONSES", f"{ERRORS}.problem_details_plugin"} <= set(setup(model))


def test_failure_handling_is_a_behaviour_hotspot():
    result, _ = report(frozen_repository(), "hotspots", "HEAD", [])
    failure = next(row for row in result["behaviours"] if row["name"].startswith("failure:"))
    assert failure["hotspot"] and {"decisions", "setup"} <= set(failure["over"])
    assert failure["path"] == "app/api/errors.py"
    assert not any(row["name"].startswith("startup:") for row in result["behaviours"])
