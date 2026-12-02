"""Exercise rules in a copy of the actual app, including its route composition."""

import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from flowcheck import git, providers, registry, rules  # noqa: E402
from flowcheck.cli import main, report  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from rule_cases import CASES  # noqa: E402

REPOSITORY = Path(__file__).resolve().parents[3]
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


@pytest.fixture
def app_copy(tmp_path):
    shutil.copytree(
        REPOSITORY / "app",
        tmp_path / "app",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (tmp_path / "app/features/surveys/repository.py").write_text(dedent(REPO_SOURCE))
    container = tmp_path / "app/core/container.py"
    container.write_text(
        container.read_text() + "\nfrom app.features.surveys.service import ProbeService\n\ndef build_probe():\n    return ProbeService()\n"
    )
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


def reset(root):
    git.git(root, "checkout", "-q", "--", ".")
    git.git(root, "clean", "-fdq")


def expected_root_cause(rule):
    return registry.rules()[rule].root_cause


@pytest.mark.parametrize("case", CASES, ids=[case.rule for case in CASES])
def test_four_configurations(app_copy, case):
    """The incorrect variant introduces the finding; corrections do not."""
    path = app_copy / case.target
    original_lines = len(path.read_text().splitlines()) if path.exists() else 0
    apply_variant(app_copy, case.target, case.bad)
    suggestion = registry.rules()[case.rule].severity == "suggestion"
    result, code = report(app_copy, "diff", "HEAD", list(case.providers), suggestions=suggestion)
    introduced = [finding for finding in result["diagnostics"]["introduced"] if finding["rule"] == case.rule]
    assert introduced, result
    assert introduced[0]["path"] == case.target
    if isinstance(case.bad, str):
        assert introduced[0]["line"] > original_lines
    assert introduced[0]["evidence"] and introduced[0]["suggestion"]
    assert introduced[0]["root_cause"] == expected_root_cause(case.rule)
    assert code == int(any(f["severity"] == "error" for f in result["diagnostics"]["introduced"]))
    for variant in case.clean:
        reset(app_copy)
        apply_variant(app_copy, case.target, variant)
        result, _ = report(app_copy, "diff", "HEAD", list(case.providers), suggestions=suggestion)
        assert not [finding for finding in result["diagnostics"]["introduced"] if finding["rule"] == case.rule], result


def test_existing_resolved_line_shifts_and_new_copies(app_copy):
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


def test_cross_module_delegation_and_affected_consumers(app_copy):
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


def test_staged_unstaged_untracked_deleted_and_renamed(app_copy):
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


def test_no_changes_and_bad_baseline(app_copy, capsys):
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


def test_syntax_and_provider_failures_are_analysis_errors(app_copy, capsys, monkeypatch):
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
    assert not any(d.rule == "FF-R6-001" for d in rules.analyse(Project(app_copy)))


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
    assert not any(d.rule == "FF-R5-001" for d in rules.analyse(Project(app_copy)))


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
    assert any(d.rule == "FF-R6-001" for d in rules.analyse(Project(app_copy)))


def test_ignored_untracked_code_is_outside_diff(app_copy):
    (app_copy / ".gitignore").write_text("app/capabilities/ignored.py\n")
    (app_copy / "app/capabilities/ignored.py").write_text("def invalid(:\n")
    result, code = report(app_copy, "diff", "HEAD", [])
    assert code == 0 and result["changed_paths"] == []


def test_requested_baseline_and_complexity_delta(app_copy):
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
    before = rules.analyse(Project(app_copy))
    finding = next(d for d in before if d.rule == case.rule)
    compared = git.compare([finding], [finding, finding])
    assert len(compared["existing"]) == 1 and len(compared["introduced"]) == 1
    promoted = git.compare([replace(finding, severity="warning")], [finding])
    assert len(promoted["introduced"]) == 1
    assert len(promoted["resolved"]) == 1
