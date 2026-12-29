"""Focused rule scenarios, with separate Git and CLI integration coverage."""

import atexit
import json
import shutil
import subprocess
import tempfile
from dataclasses import replace
from functools import cache
from pathlib import Path
from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from flowcheck import git, providers, registry, rules  # noqa: E402
from flowcheck.cli import main, report  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from rule_cases import CASES  # noqa: E402
from support import build_app, build_module, build_scenario, check_rules  # noqa: E402

REPOSITORY = Path(__file__).resolve().parents[3] / "backend"
SERVICE = "app/features/surveys/service.py"
REPO_SOURCE = """
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.orm import Survey

async def get(session: AsyncSession, survey_id: int):
    return await session.get(Survey, survey_id)

async def get_questions(session: AsyncSession, survey_id: int):
    return await session.get(Survey, survey_id)

async def get_settings(session: AsyncSession, survey_id: int):
    return await session.get(Survey, survey_id)
"""


def build_app_copy(tmp_path):
    """The application as every scenario starts: committed, so variants can be reset."""
    build_scenario(tmp_path, "routes")
    for arguments in (
        ["init", "-q"],
        ["add", "app"],
        [
            "-c",
            "user.name=Flowcheck Tests",
            "-c",
            "user.email=flowcheck@example.test",
            "commit",
            "-qm",
            "baseline",
        ],
    ):
        git.git(tmp_path, *arguments)
    return tmp_path


@pytest.fixture
def app_copy(tmp_path):
    return build_app(tmp_path)


@pytest.fixture
def git_app(tmp_path):
    return build_app_copy(tmp_path)


@cache
def baseline_findings(rule: str, suggestions: bool, fixture: str):
    project = baseline_project(fixture)
    return scenario_findings(project.root, rule, suggestions, project)


@cache
def baseline_project(fixture):
    root = Path(tempfile.mkdtemp(prefix="flowcheck-baseline-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    build_scenario(root, fixture)
    project = Project(root)
    atexit.register(project.close)
    return project


def scenario_findings(root, rule, suggestions, project=None):
    project = project or Project(root)
    try:
        found = rules.analyse(project, {rule})
        return [f for f in found if (f.severity == "suggestion") == suggestions]
    finally:
        project.close()


def introduced(root, case, suggestions, original_lines):
    findings = scenario_findings(root, case.rule, suggestions)
    if case.fixture == "module":
        # The appended snippet is the subject. There is no reason to analyse
        # unchanged fixture code a second time just to subtract its findings.
        return [f.to_dict() for f in findings if f.path == case.target and f.line > original_lines]
    comparison = git.compare(baseline_findings(case.rule, suggestions, case.fixture), findings)
    return [finding.to_dict() for finding in comparison["introduced"]]


def write_variant(root, target, original, source):
    path = root / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(original + "\n" + dedent(source))


def apply_variant(root, target, variant):
    if callable(variant):
        variant(root)
    else:
        path = root / target
        write_variant(root, target, path.read_text() if path.exists() else "", variant)


def expected_root_cause(rule):
    return registry.rules()[rule].root_cause


RULE_CASES = [case for case in CASES if not case.providers]
PROVIDER_CASES = [case for case in CASES if case.providers]


@pytest.mark.parametrize(
    "case",
    [pytest.param(case, marks=pytest.mark.inferred_types) if case.inferred_types else case for case in RULE_CASES],
    ids=[case.rule for case in RULE_CASES],
)
def test_four_configurations(tmp_path, case):
    """The incorrect variant introduces the finding; corrections do not."""
    sources = tuple(dedent(v) for v in (case.bad, *case.clean)) if case.fixture == "module" else ()
    app_copy = build_scenario(tmp_path, case.fixture, case.target, sources)
    initial = {path.relative_to(app_copy): path.read_bytes() for path in (app_copy / "app").rglob("*.py")}
    path = app_copy / case.target
    original_lines = len(path.read_text().splitlines()) if path.exists() else 0
    apply_variant(app_copy, case.target, case.bad)
    suggestion = registry.rules()[case.rule].severity == "suggestion"
    added = introduced(app_copy, case, suggestion, original_lines)
    found = [finding for finding in added if finding["rule"] == case.rule]
    assert found, added
    assert found[0]["path"] == case.target
    if isinstance(case.bad, str):
        assert found[0]["line"] > original_lines
    assert found[0]["evidence"] and found[0]["suggestion"]
    assert found[0]["root_cause"] == expected_root_cause(case.rule)
    for variant in case.clean:
        for path in (app_copy / "app").rglob("*.py"):
            if path.relative_to(app_copy) not in initial:
                path.unlink()
        for name, source in initial.items():
            (app_copy / name).write_bytes(source)
        apply_variant(app_copy, case.target, variant)
        added = introduced(app_copy, case, suggestion, original_lines)
        assert not [finding for finding in added if finding["rule"] == case.rule], added


@pytest.mark.parametrize("case", PROVIDER_CASES, ids=[case.rule for case in PROVIDER_CASES])
def test_provider_scenarios_in_one_invocation(tmp_path, case):
    # Independent modules let one real provider run check all variants together.
    variants = (case.bad, *case.clean)
    build_module(tmp_path, SERVICE)
    prelude = (tmp_path / SERVICE).read_text()
    for index, variant in enumerate(variants):
        assert isinstance(variant, str)
        (tmp_path / f"app/scenario_{index}.py").write_text(prelude + "\n" + dedent(variant))
    project = Project(tmp_path)
    try:
        found = [item for item in providers.collect(case.providers[0], project) if item.rule == case.rule]
        assert found and {item.path for item in found} == {"app/scenario_0.py"}
        assert all(item.evidence and item.suggestion for item in found)
    finally:
        project.close()


def test_existing_resolved_line_shifts_and_new_copies(git_app, focused_cli):
    focused_cli("FF-R2-001")
    app_copy = git_app
    case = CASES[1]
    path = app_copy / SERVICE
    original = path.read_text()
    write_variant(app_copy, SERVICE, original, case.bad)
    git.git(app_copy, "add", "app")
    git.git(
        app_copy,
        "-c",
        "user.name=Flowcheck Tests",
        "-c",
        "user.email=flowcheck@example.test",
        "commit",
        "-qm",
        "existing violation",
    )
    path.write_text("\n\n# line shift\n" + path.read_text())
    result, code = report(app_copy, "diff", "HEAD", [])
    assert code == 0
    assert any(f["rule"] == case.rule for f in result["diagnostics"]["existing"])
    assert not result["diagnostics"]["introduced"]
    write_variant(app_copy, SERVICE, original, case.clean[0])
    result, code = report(app_copy, "diff", "HEAD", [])
    assert code == 0
    assert any(f["rule"] == case.rule for f in result["diagnostics"]["resolved"])


def test_cross_module_delegation_and_affected_consumers(git_app, focused_cli):
    focused_cli("FF-R1-001")
    app_copy = git_app
    path = app_copy / SERVICE
    path.write_text(path.read_text() + "\nfrom app.capabilities.probe import second\n\ndef first(data):\n    return second(data)\n")
    capability = app_copy / "app/capabilities/probe.py"
    capability.write_text("def second(data):\n    return str(data)\n")
    git.git(app_copy, "add", "app")
    git.git(
        app_copy,
        "-c",
        "user.name=Flowcheck Tests",
        "-c",
        "user.email=flowcheck@example.test",
        "commit",
        "-qm",
        "consumer",
    )
    capability.write_text("def second(data):\n    return third(data)\ndef third(data):\n    return str(data)\n")
    result, _ = report(app_copy, "diff", "HEAD", [])
    assert SERVICE not in result["changed_paths"]
    assert SERVICE in result["scope"]
    assert any(f["rule"] == "FF-R1-001" and f["path"] == SERVICE for f in result["diagnostics"]["introduced"])


def test_staged_unstaged_untracked_deleted_and_renamed(git_app, focused_cli):
    focused_cli("FF-R2-001", "FF-R8-001", "FF-R3-009")
    app_copy = git_app
    source = app_copy / SERVICE
    source.write_text(source.read_text() + "\n# staged\n")
    git.git(app_copy, "add", SERVICE)
    source.write_text(source.read_text() + "\n# unstaged\n")
    untracked = app_copy / "app/capabilities/untracked.py"
    untracked.write_text("value = 1\n")
    deleted = "app/features/health/errors.py"
    (app_copy / deleted).unlink()
    renamed = "app/features/surveys/renamed.py"
    git.git(app_copy, "mv", "app/features/surveys/schemas.py", renamed)
    status = git.git(app_copy, "status", "--porcelain=v1")
    result, _ = report(app_copy, "diff", "HEAD", [])
    assert {
        SERVICE,
        untracked.relative_to(app_copy).as_posix(),
        deleted,
        renamed,
    } <= set(result["changed_paths"])
    assert git.git(app_copy, "status", "--porcelain=v1") == status
    assert git.rename_map(app_copy, git.resolve_base(app_copy, "HEAD"))["app/features/surveys/schemas.py"] == renamed


def test_backend_diff_uses_backend_paths_for_renames_and_ignores_siblings(tmp_path):
    nested = tmp_path / "backend"
    nested.mkdir()
    git.git(tmp_path, "init", "-q")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/outside.py").write_text("old = True\n")
    (nested / "app").mkdir()
    (nested / "app/old.py").write_text("original = True\n")
    git.git(tmp_path, "add", ".")
    git.git(tmp_path, "-c", "user.name=Tests", "-c", "user.email=test@example.org", "commit", "-qm", "before")
    git.git(nested, "mv", "app/old.py", "app/moved.py")
    (nested / "app/new.py").write_text("new = True\n")
    git.snapshot(nested, "HEAD", tmp_path / "before")
    git.snapshot_worktree(nested, tmp_path / "after")
    assert sorted(p.name for p in (tmp_path / "before/app").iterdir()) == ["old.py"]
    assert sorted(p.name for p in (tmp_path / "after/app").iterdir()) == ["moved.py", "new.py"]
    assert git.rename_map(nested, "HEAD") == {"app/old.py": "app/moved.py"}
    (nested / "app/moved.py").write_text("unstaged = True\n")
    git.snapshot(nested, None, tmp_path / "staged")
    assert (tmp_path / "staged/app/moved.py").read_text() == "original = True\n"
    assert not (tmp_path / "staged/app/new.py").exists()
    assert git.rename_map(nested, "HEAD", staged=True) == {"app/old.py": "app/moved.py"}


def test_no_changes_and_bad_baseline(git_app, capsys, focused_cli):
    focused_cli()
    app_copy = git_app
    result, code = report(app_copy, "diff", "HEAD", [])
    assert code == 0 and result["scope"] == []
    assert not any(result["diagnostics"].values())
    assert all(metric["change"] == 0 for metric in result["metrics"].values())
    assert (
        main(
            [
                "diff",
                "--root",
                str(app_copy),
                "--base",
                "missing-ref",
                "--providers",
                "none",
                "--format",
                "json",
            ]
        )
        == 2
    )
    assert "error" in json.loads(capsys.readouterr().out)


def test_a_namespace_import_is_not_also_an_import_of_app(tmp_path):
    # Grimp records a regular module's import it cannot resolve (a module in a
    # directory without __init__.py) as one of the external package of that
    # name: app. Only the real target is an import.
    root = build_app(tmp_path)
    for package in ("app/integrations", "app/features", "app/features/notify"):
        (root / package).mkdir(parents=True, exist_ok=True)
        (root / package / "__init__.py").touch()
    (root / "app/features/notify/service.py").write_text("from app.integrations.auth0.auth0 import create_auth0_client\n")
    project = Project(root)
    try:
        imported = project.graph.find_modules_directly_imported_by("app.features.notify.service")
        assert imported == {"app.integrations.auth0.auth0"}
    finally:
        project.close()


def test_namespace_imports_and_boundary_contract(app_copy):
    project = Project(app_copy)
    assert "app.integrations.auth0.auth0" in project.graph.modules
    assert "app.integrations.auth0.auth0" in project.graph.find_modules_directly_imported_by("app.api.middleware.authentication")
    # Real route delegates normally; Grant and verified JWT sub checks stay valid:
    # no lifecycle, validation or route-boundary findings. (Other rules, such as
    # unused code, legitimately report this fixture's own helpers.)
    findings = rules.analyse(project)
    boundary_rules = {"FF-R3-002", "FF-R3-003", "FF-R3-004", "FF-R3-005"}
    # FF-R2-006 (sequential releases in one finally) is a real finding in
    # app/integrations/observability.py, unrelated to these lifetimes.
    known = {"FF-R2-006"}
    assert [f for f in findings if (f.root_cause in {"R2", "R5"} or f.rule in boundary_rules) and f.rule not in known] == []
    routes = (app_copy / "app/features/surveys/routes.py").read_text()
    assert "guards=[require_permission]" in routes
    assert "route_handlers=[get_survey]" in routes


def test_syntax_and_provider_failures_are_analysis_errors(app_copy, capsys, monkeypatch, focused_cli):
    focused_cli()
    source = app_copy / SERVICE
    original = source.read_text()
    source.write_text("def invalid(:\n")
    assert (
        main(
            [
                "check",
                "--root",
                str(app_copy),
                "--providers",
                "none",
                "--format",
                "json",
            ]
        )
        == 2
    )
    assert "error" in json.loads(capsys.readouterr().out)
    source.write_text(original)

    def failed(*args, **kwargs):
        raise subprocess.TimeoutExpired("ruff", 1)

    monkeypatch.setattr(providers, "run_json", failed)
    assert (
        main(
            [
                "check",
                "--root",
                str(app_copy),
                "--providers",
                "ruff",
                "--format",
                "json",
            ]
        )
        == 2
    )
    assert "error" in json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    "intervening",
    [
        "survey_id = 2",
        "await session.commit()",
        "await session.rollback()",
        "first.title = 'changed'",
        "await session.flush()",
        "unknown(first)",
    ],
)
def test_read_guarantees_are_invalidated(app_copy, intervening):
    source = (
        "from app.features.surveys import repository\nasync def probe(session, survey_id):\n    first = await repository.get(session, survey_id)\n    "
        + intervening
        + "\n    second = await repository.get(session, survey_id)\n    return first, second\n"
    )
    path = app_copy / SERVICE
    path.write_text(path.read_text() + "\n" + source)
    assert not any(d.rule == "FF-R6-001" for d in check_rules(app_copy, "FF-R6-001"))


def test_custom_validators_require_revalidation(app_copy):
    source = """
        from pydantic import BaseModel, model_validator
        class Custom(BaseModel):
            value: int
            @model_validator(mode="after")
            def check(self):
                return self
        def probe(raw):
            data = Custom.model_validate(raw)
            return Custom.model_validate(data)
    """
    path = app_copy / SERVICE
    write_variant(app_copy, SERVICE, path.read_text(), source)
    assert not any(d.rule == "FF-R5-001" for d in check_rules(app_copy, "FF-R5-001"))


def test_missing_result_guard_preserves_read(app_copy):
    source = """
        from app.features.surveys import repository
        async def probe(session, survey_id):
            first = await repository.get(session, survey_id)
            if first is None:
                raise LookupError("missing")
            second = await repository.get(session, survey_id)
            return first, second
    """
    path = app_copy / SERVICE
    write_variant(app_copy, SERVICE, path.read_text(), source)
    assert any(d.rule == "FF-R6-001" for d in check_rules(app_copy, "FF-R6-001"))


def test_ignored_untracked_code_is_outside_diff(git_app, focused_cli):
    focused_cli()
    app_copy = git_app
    (app_copy / ".gitignore").write_text("app/capabilities/ignored.py\n")
    (app_copy / "app/capabilities/ignored.py").write_text("def invalid(:\n")
    result, code = report(app_copy, "diff", "HEAD", [])
    assert code == 0 and result["changed_paths"] == []


def test_requested_baseline_and_complexity_delta(git_app, focused_cli):
    focused_cli()
    app_copy = git_app
    path = app_copy / SERVICE
    path.write_text(path.read_text() + "\ndef probe(value):\n    if value:\n        return 1\n    return 0\n")
    result, code = report(app_copy, "diff", git.resolve_base(app_copy, "HEAD"), [])
    assert code == 0
    assert result["metrics"]["cognitive_complexity"]["change"] == 1


def test_duplicate_findings_are_matched_as_multisets(app_copy):
    case = CASES[1]
    path = app_copy / SERVICE
    original = path.read_text()
    write_variant(app_copy, SERVICE, original, case.bad)
    before = check_rules(app_copy, case.rule)
    finding = next(d for d in before if d.rule == case.rule)
    compared = git.compare([finding], [finding, finding])
    assert len(compared["existing"]) == 1 and len(compared["introduced"]) == 1
    promoted = git.compare([replace(finding, severity="warning")], [finding])
    assert len(promoted["introduced"]) == 1
    assert len(promoted["resolved"]) == 1
