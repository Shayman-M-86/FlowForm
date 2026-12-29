"""The rule registry is the single source of truth, and the engine honours it."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("flowcheck")

from flowcheck import architecture as a  # noqa: E402
from flowcheck import engine, policy, providers, registry  # noqa: E402
from flowcheck.cli import TABLE_HEADER, main  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.registry import hit  # noqa: E402
from flowcheck.semantic.model import EventKind  # noqa: E402
from flowcheck.sites import (  # noqa: E402
    CallSite,
    FunctionSite,
    Handler,
    ImportSite,
    ModuleSite,
    ProjectSite,
)
from rule_cases import CASES  # noqa: E402
from support import SERVICE, append  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402

README = Path(__file__).resolve().parents[1] / "README.md"
START, END = "<!-- flowcheck:rules:start -->", "<!-- flowcheck:rules:end -->"
PROVIDER_START = "<!-- flowcheck:providers:start -->"
PROVIDER_END = "<!-- flowcheck:providers:end -->"
SUBJECTS = {
    ProjectSite,
    ModuleSite,
    ImportSite,
    FunctionSite,
    CallSite,
    Handler,
    *EventKind,
}
ANALYSIS = [item for item in registry.rules().values() if item.kind == "analysis"]


def test_rule_ids_are_unique_well_formed_and_documented():
    for item in registry.rules().values():
        assert item.message and item.suggestion and item.detection
        assert item.severity in {"error", "warning", "suggestion"}
        if item.kind == "provider":
            provider, _ = item.id.split("/", 1)
            assert provider in providers.PROVIDERS and item.root_cause
            assert not item.checks and policy.known(item.id)
            continue
        # R: a root cause; S: suppression policy; C: complexity and M:
        # modernisation and N: conventions, no root cause.
        assert re.fullmatch(r"FF-(R\d|S|C|M|N)-\d{3}", item.id), item.id
        if item.kind == "analysis":
            category = item.id.split("-")[1]
            assert item.root_cause == (None if category in {"C", "M", "N"} else category)
    with pytest.raises(ValueError):
        registry.rule(
            "FF-R1-001",
            root_cause="R1",
            severity="warning",
            message="m",
            suggestion="s",
            detection="d",
        )


@pytest.mark.parametrize("item", ANALYSIS, ids=[item.id for item in ANALYSIS])
def test_every_analysis_rule_has_checks_and_a_four_configuration_case(item):
    assert item.checks, f"{item.id} has no checks"
    assert all(check.subject in SUBJECTS for check in item.checks)
    assert any(not check.fallback for check in item.checks)
    cases = [case for case in CASES if case.rule == item.id]
    assert cases, f"Add a Case for {item.id} to tests/rule_cases.py"
    assert all(case.clean for case in cases)
    assert all(other in registry.rules() for other in item.supersedes)
    assert policy.known(item.id)


def test_policy_rules_cannot_be_suppressed_or_configured():
    for item in registry.rules().values():
        if item.kind == "policy":
            assert not item.checks and not policy.known(item.id)


@pytest.mark.parametrize(
    ("start", "end", "provider"),
    [(START, END, False), (PROVIDER_START, PROVIDER_END, True)],
    ids=["rules", "providers"],
)
def test_readme_tables_are_generated_from_the_registry(start, end, provider):
    text = README.read_text()
    assert start in text and end in text
    block = text.split(start, 1)[1].split(end, 1)[0].strip().splitlines()
    assert block == [*TABLE_HEADER, *registry.documentation_table(provider)], "Regenerate the README tables with `flowcheck rules`"


def test_rules_command_lists_the_registry(capsys):
    assert main(["rules", "--format", "json"]) == 0
    listed = json.loads(capsys.readouterr().out)["rules"]
    assert [row["rule"] for row in listed] == list(registry.rules())


# Engine behaviour with temporary rules -------------------------------------------


@pytest.fixture
def temporary_rules():
    declared = []

    def declare(id, **spec):
        defaults = {
            "root_cause": "R8",
            "severity": "warning",
            "message": f"{id} default message.",
            "suggestion": f"{id} default suggestion.",
            "detection": f"{id} detection",
        }
        item = registry.rule(id, **{**defaults, **spec})
        declared.append(item)
        return item

    yield declare
    for item in declared:
        del registry._RULES[item.id]


def probe_calls(call, ctx):
    if call.function.name.endswith(".probe") and call.target == "builtins.str":
        yield hit(call.node, "str() in probe")


def test_new_rule_needs_only_a_declaration_and_a_check(app_copy, temporary_rules):
    """Adding a rule: declare it, attach a check. Metadata, location, policy
    and configuration all follow from the registry."""
    append(app_copy, SERVICE, "def probe(value):\n    return str(value)\n")
    rule = temporary_rules("FF-R8-901", severity="error")
    rule.check(CallSite)(probe_calls)

    found = [d for d in engine.analyse(Project(app_copy), {rule.id}) if d.rule == rule.id]
    assert len(found) == 1
    finding = found[0]
    assert (finding.path, finding.symbol) == (SERVICE, "probe")
    assert finding.root_cause == "R8" and finding.severity == "error"
    assert finding.confidence == "confirmed"
    assert finding.message == rule.message and finding.suggestion == rule.suggestion
    assert finding.evidence == ("str() in probe",) and finding.anchor == "str(value)"
    assert policy.known(rule.id)


def test_primary_report_replaces_fallback_and_supersedes_drops(app_copy, temporary_rules):
    append(app_copy, SERVICE, "def probe(value):\n    return str(value)\n")
    project = Project(app_copy)
    primary = temporary_rules("FF-R8-902")
    primary.check(CallSite)(probe_calls)

    @primary.check(CallSite, fallback=True)
    def fallback(call, ctx):
        for item in probe_calls(call, ctx):
            yield hit(item.node, "fallback evidence", message="Fallback message.")

    weaker = temporary_rules("FF-R8-903")
    weaker.check(CallSite)(probe_calls)
    stronger = temporary_rules("FF-R8-904", supersedes=("FF-R8-903",))
    stronger.check(CallSite)(probe_calls)

    checks = [*primary.checks, *weaker.checks, *stronger.checks]
    found = engine.resolve(engine.run(project, checks))
    assert [d.rule for d in found] == ["FF-R8-902", "FF-R8-904"]
    assert found[0].message == primary.message
    assert found[0].evidence == ("str() in probe",)

    # Without a primary report the fallback stands on its own.
    alone = engine.resolve(engine.run(project, [primary.checks[1]]))
    assert [d.message for d in alone] == ["Fallback message."]


def test_severity_override_derives_confidence(app_copy, temporary_rules):
    append(app_copy, SERVICE, "def probe(value):\n    return str(value)\n")
    rule = temporary_rules("FF-R8-905", severity="error")

    @rule.check(CallSite)
    def downgraded(call, ctx):
        for item in probe_calls(call, ctx):
            yield hit(item.node, "uncertain", severity="warning")

    [finding] = engine.resolve(engine.run(Project(app_copy), rule.checks))
    assert (finding.severity, finding.confidence) == ("warning", "suspected")


def test_event_checks_receive_one_group_per_site_and_target(app_copy, temporary_rules):
    append(
        app_copy,
        SERVICE,
        "from app.features.surveys import repository\nasync def probe(session, survey_id):\n    return await repository.get(session, survey_id)\n",
    )
    rule = temporary_rules("FF-R8-906")
    groups = []

    @rule.check(EventKind.READ)
    def reads(events, ctx):
        groups.append(events)
        return ()

    engine.run(Project(app_copy), rule.checks)
    probe = [g for g in groups if g[0].source.symbol == "probe"]
    assert len(probe) == 1
    assert {event.kind for event in probe[0]} == {EventKind.READ}
    assert len({(e.source.line, e.target) for e in probe[0]}) == 1


def test_allowlisted_ruff_codes_exist_and_are_stable():
    """A misspelt or preview-only code would silently never match."""
    completed = subprocess.run(
        [sys.executable, "-m", "ruff", "rule", "--all", "--output-format", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    stable = {item["code"] for item in json.loads(completed.stdout) if not item.get("preview")}
    assert set(registry.provider_rules("ruff")) <= stable


def test_rules_only_see_subjects_in_their_paths(app_copy, temporary_rules):
    seen = []
    rule = temporary_rules("FF-R8-907", paths=("app/integrations/**", "!app/integrations/auth0/**"))

    @rule.check(FunctionSite)
    def functions(site, ctx):
        seen.append(site.module)
        return ()

    @rule.check(ModuleSite)
    def files(site, ctx):
        seen.append(site.module)
        return ()

    engine.run(Project(app_copy), rule.checks)
    assert seen and all(a.inside(module, "app.integrations") for module in seen)
    assert not any(module.startswith("app.integrations.auth0") for module in seen)


def test_roles_and_path_patterns():
    assert a.role("app/features/surveys/routes.py") == "routes"
    assert a.role("app/features/surveys/services/export.py") == "service"
    assert a.role("app/features/surveys/helpers.py") == ""
    assert a.role("app/integrations/auth0/auth0.py") == "integrations"
    assert a.role("app/features/surveys/routes/publish.py") == "routes"
    assert a.patterns("routes") == ("app/features/*/routes.py", "app/features/*/routes/**")
    assert a.matches("app/features/x/service.py", a.feature_business_paths())
    assert not a.matches("app/features/x/routes.py", a.feature_business_paths())
    assert not a.matches("app/features/x/routes/publish.py", a.feature_business_paths())
    assert a.matches("app/core/app.py", ())  # no patterns: everywhere
    assert a.feature_package("app/features/surveys/services/export.py") == "app/features/surveys"
    assert a.feature_package("app/features/__init__.py") == ""
