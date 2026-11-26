"""Project-owned policy, value-type construction and the contracts command."""

import json
from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from flowcheck import providers  # noqa: E402
from flowcheck.cli import main, report  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.rules import analyse  # noqa: E402
from flowcheck.semantic import contracts  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402

SERVICE = "app/features/surveys/service.py"
CAPABILITY = "app/capabilities/probe.py"
VIOLATION = "from litestar import Request{comment}\n\ndef probe(request: Request):\n    return request\n"


def append(root, path, source):
    file = root / path
    file.write_text(file.read_text() + "\n" + dedent(source))


def check(root):
    result, code = report(root, "check", "HEAD", [])
    return {finding["rule"]: finding for finding in result["diagnostics"]}, result, code


def test_core_raised_errors_and_enums_are_not_startup_dependencies(app_copy):
    append(
        app_copy,
        "app/core/container.py",
        """
        import enum
        from app.core.errors import ApplicationError
        class Mode(enum.StrEnum):
            READ = "read"
        def must(value):
            if value is None:
                raise ApplicationError()
            return Mode("read")
        """,
    )
    append(
        app_copy,
        SERVICE,
        """
        from app.core.container import Mode
        from app.core.errors import ApplicationError
        def probe(value):
            if not value:
                raise ApplicationError()
            return Mode("read")
        """,
    )
    assert not [f for f in analyse(Project(app_copy)) if f.rule == "FF-R2-001"]


@pytest.mark.parametrize("placement", ["inline", "above"])
def test_justified_suppression_hides_the_finding(app_copy, placement):
    comment = "  # flowcheck: ignore[FF-R3-001] adapter owns this import"
    source = (
        VIOLATION.format(comment=comment)
        if placement == "inline"
        else comment.strip() + "\n" + VIOLATION.format(comment="")
    )
    (app_copy / CAPABILITY).write_text(source)
    findings, result, code = check(app_copy)
    assert "FF-R3-001" not in findings and code == 0
    assert result["suppressed"] == 1
    assert not {"FF-S-001", "FF-S-002"} & findings.keys()


def test_unjustified_and_stale_suppressions_are_reported(app_copy):
    (app_copy / CAPABILITY).write_text(
        VIOLATION.format(comment="  # flowcheck: ignore[FF-R3-001]")
    )
    findings, result, code = check(app_copy)
    assert findings["FF-R3-001"]["severity"] == "error" and code == 1
    assert findings["FF-S-001"]["severity"] == "warning"
    assert result["suppressed"] == 0

    (app_copy / CAPABILITY).write_text(
        "value = 1  # flowcheck: ignore[FF-R3-001] no longer needed\n"
    )
    findings, _, code = check(app_copy)
    assert findings["FF-S-002"]["severity"] == "warning" and code == 0


def test_provider_suppression_is_not_stale_when_provider_skipped(app_copy):
    (app_copy / CAPABILITY).write_text(
        "value = 1  # flowcheck: ignore[ruff/TRY203] generated constant\n"
    )
    findings, _, _ = check(app_copy)
    assert "FF-S-002" not in findings


def test_suppressing_a_provider_diagnostic_outside_the_allowlist_is_unknown(app_copy):
    (app_copy / CAPABILITY).write_text(
        "value = 1  # flowcheck: ignore[ruff/E501] long generated constant\n"
    )
    findings, _, _ = check(app_copy)
    assert "unknown rules" in findings["FF-S-001"]["message"]


def test_project_configuration_can_downgrade_or_disable_rules(app_copy, capsys):
    (app_copy / CAPABILITY).write_text(VIOLATION.format(comment=""))
    pyproject = app_copy / "pyproject.toml"
    pyproject.write_text('[tool.flowcheck]\nwarn = ["FF-R3-001"]\n')
    findings, _, code = check(app_copy)
    assert findings["FF-R3-001"]["severity"] == "warning" and code == 0

    pyproject.write_text('[tool.flowcheck]\nignore = ["FF-R3-001"]\n')
    findings, _, code = check(app_copy)
    assert "FF-R3-001" not in findings and code == 0

    pyproject.write_text('[tool.flowcheck]\nignore = ["FF-R3-01"]\n')
    arguments = ["check", "--root", str(app_copy), "--providers", "none"]
    assert main([*arguments, "--format", "json"]) == 2
    assert "unknown rules" in json.loads(capsys.readouterr().out)["error"]


def test_providers_report_only_allowlisted_diagnostics(app_copy):
    """Conventional lint and type errors stay with the standalone tools."""
    append(
        app_copy,
        SERVICE,
        "import os\n"  # ruff F401 and an ordinary type error are not allowlisted
        "def probe(items: list[str]) -> int:\n"
        "    names = list(x for x in items)\n"  # ruff C400
        "    if isinstance(items, list):\n"  # pyright reportUnnecessaryIsInstance
        "        return str(names[0])\n"  # pyrefly unnecessary-type-conversion
        "    return 0\n",
    )
    project = Project(app_copy)
    found = {
        f.rule: f
        for name in providers.PROVIDERS
        for f in providers.collect(name, project)
        if f.path == SERVICE
    }
    assert set(found) == {
        "ruff/C400",
        "pyright/reportUnnecessaryIsInstance",
        "pyrefly/unnecessary-type-conversion",
    }
    assert all(f.severity == "warning" and f.root_cause for f in found.values())


def test_contracts_report_changed_security_models(app_copy, capsys):
    assert main(["contracts", "--root", str(app_copy)]) == 0
    assert "reviewed" in capsys.readouterr().out
    append(
        app_copy,
        "app/api/guards/permissions/tokens.py",
        "def read(*args):\n    return None\n",
    )
    assert main(["contracts", "--root", str(app_copy), "--format", "json"]) == 1
    rows = {
        row["symbol"]: row for row in json.loads(capsys.readouterr().out)["contracts"]
    }
    changed = rows["app.api.guards.permissions.tokens.read"]
    assert changed["status"] == "changed"
    assert changed["reviewed"] == contracts.SECURITY_CONTRACTS[changed["symbol"]]


def test_same_module_logger_is_modeled(app_copy):
    unresolved = Project(app_copy).execution().summary()["unresolved"]
    assert not [item for item in unresolved if item["target"].startswith("logger.")]


def test_path_overrides_apply_only_to_matching_files(app_copy, capsys):
    append(
        app_copy,
        "app/features/surveys/routes.py",
        "def leftover_helper():\n    return 1\n",
    )
    pyproject = app_copy / "pyproject.toml"

    def configure(text):
        pyproject.write_text(text)
        return check(app_copy)[0]

    base = '[[tool.flowcheck.paths]]\nmatch = {match}\n{key} = ["FF-R3-009"]\n'
    assert "FF-R3-009" not in configure(
        base.format(match='["app/features/surveys/**"]', key="ignore")
    )
    assert "FF-R3-009" in configure(
        base.format(match='["app/integrations/**"]', key="ignore")
    )
    downgraded = configure(base.format(match='["app/features/**"]', key="warn"))
    assert downgraded["FF-R3-009"]["severity"] == "warning"
    excluded = configure(
        base.format(match='["app/features/**", "!app/features/surveys/**"]', key="warn")
    )
    assert excluded["FF-R3-009"]["severity"] == "error"

    pyproject.write_text('[[tool.flowcheck.paths]]\nignore = ["FF-R3-009"]\n')
    arguments = [
        "check",
        "--root",
        str(app_copy),
        "--providers",
        "none",
        "--format",
        "json",
    ]
    assert main(arguments) == 2
    assert "match" in json.loads(capsys.readouterr().out)["error"]
