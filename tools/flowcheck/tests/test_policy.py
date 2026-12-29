"""Project-owned policy, value-type construction and the contracts command."""

import json
from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from flowcheck import engine, providers  # noqa: E402
from flowcheck.cli import analyse_all, main  # noqa: E402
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
    selected = frozenset({"FF-R3-001", "FF-R3-009"})
    [(_, findings, suppressed)] = analyse_all([root], [], only=selected)
    result = {"diagnostics": [finding.to_dict() for finding in findings], "suppressed": len(suppressed)}
    return {finding.rule: finding.to_dict() for finding in findings}, result, int(any(f.severity == "error" for f in findings))


def test_core_raised_errors_and_enums_are_not_startup_dependencies(app_copy):
    append(
        app_copy,
        "app/core/app.py",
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
        from app.core.app import Mode
        from app.core.errors import ApplicationError
        def probe(value):
            if not value:
                raise ApplicationError()
            return Mode("read")
        """,
    )
    assert not [f for f in analyse(Project(app_copy), {"FF-R2-001"}) if f.rule == "FF-R2-001"]


@pytest.mark.parametrize("placement", ["inline", "above"])
def test_justified_suppression_hides_the_finding(app_copy, placement):
    comment = "  # flowcheck: ignore[FF-R3-001] adapter owns this import"
    source = VIOLATION.format(comment=comment) if placement == "inline" else comment.strip() + "\n" + VIOLATION.format(comment="")
    _, before, _ = check(app_copy)  # the application's own justified suppressions
    (app_copy / CAPABILITY).write_text(source)
    findings, result, code = check(app_copy)
    assert "FF-R3-001" not in findings and code == 0
    assert result["suppressed"] == before["suppressed"] + 1
    assert not {"FF-S-001", "FF-S-002"} & findings.keys()


def test_unjustified_and_stale_suppressions_are_reported(app_copy):
    _, before, _ = check(app_copy)  # the application's own justified suppressions
    (app_copy / CAPABILITY).write_text(VIOLATION.format(comment="  # flowcheck: ignore[FF-R3-001]"))
    findings, result, code = check(app_copy)
    assert findings["FF-R3-001"]["severity"] == "error" and code == 1
    assert findings["FF-S-001"]["severity"] == "warning"
    assert result["suppressed"] == before["suppressed"]  # the unjustified one is not applied

    (app_copy / CAPABILITY).write_text("value = 1  # flowcheck: ignore[FF-R3-001] no longer needed\n")
    findings, _, code = check(app_copy)
    assert findings["FF-S-002"]["severity"] == "warning" and code == 0


def test_provider_suppression_is_not_stale_when_provider_skipped(app_copy):
    (app_copy / CAPABILITY).write_text("value = 1  # flowcheck: ignore[ruff/TRY203] generated constant\n")
    findings, _, _ = check(app_copy)
    assert "FF-S-002" not in findings


def test_a_suppression_is_only_stale_when_its_rule_ran(app_copy):
    (app_copy / CAPABILITY).write_text("value = 1  # flowcheck: ignore[FF-R3-001] no longer needed\n")
    [(_, others, _)] = analyse_all([app_copy], [], only=frozenset({"FF-R3-009"}))
    assert not any(f.rule == "FF-S-002" and f.path == CAPABILITY for f in others)
    [(_, its_own, _)] = analyse_all([app_copy], [], only=frozenset({"FF-R3-001"}))
    assert any(f.rule == "FF-S-002" and f.path == CAPABILITY for f in its_own)


def test_selected_rules_run_with_the_rules_that_supersede_them():
    assert {check.rule.id for check in engine.checks_for({"FF-R2-002"})} == {"FF-R2-002", "FF-R2-003"}
    assert {check.rule.id for check in engine.checks_for({"FF-R3-009"})} == {"FF-R3-009"}


def test_suppressing_a_provider_diagnostic_outside_the_allowlist_is_unknown(app_copy):
    (app_copy / CAPABILITY).write_text("value = 1  # flowcheck: ignore[ruff/E501] long generated constant\n")
    findings, _, _ = check(app_copy)
    assert "unknown rules" in findings["FF-S-001"]["message"]


def test_project_configuration_can_downgrade_or_disable_rules(app_copy, capsys, focused_cli):
    focused_cli("FF-R3-001")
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
    source = (app_copy / SERVICE).read_text().splitlines()
    line = next(index for index, text in enumerate(source, 1) if "names = list(" in text)
    # Provider execution is covered by the catalogue's real-provider scenarios.
    # Here the contract is filtering and mapping each provider's wire format.
    raw = {
        "ruff": [
            {"code": code, "filename": str(app_copy / SERVICE), "location": {"row": line, "column": 5}, "message": "provider message"}
            for code in ("C400", "F401")
        ],
        "pyrefly": {
            "errors": [
                {"name": code, "path": str(app_copy / SERVICE), "line": line, "column": 5, "description": "provider message"}
                for code in ("unnecessary-type-conversion", "bad-return")
            ]
        },
        "pyright": {
            "summary": {"filesAnalyzed": 1},
            "generalDiagnostics": [
                {"rule": code, "file": str(app_copy / SERVICE), "range": {"start": {"line": line - 1, "character": 4}}, "message": "provider message"}
                for code in ("reportUnnecessaryIsInstance", "reportReturnType")
            ],
        },
    }
    try:
        found = {f.rule: f for name, result in raw.items() for f in providers.PROVIDERS[name][1](project, result)}
    finally:
        project.close()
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
        "class PermissionTokens:\n    def read(self, token):\n        return None\n",
    )
    assert main(["contracts", "--root", str(app_copy), "--format", "json"]) == 1
    rows = {row["symbol"]: row for row in json.loads(capsys.readouterr().out)["contracts"]}
    changed = rows["app.api.guards.permissions.tokens.PermissionTokens.read"]
    assert changed["status"] == "changed"
    assert changed["kind"] == "security"
    assert changed["reviewed"] == contracts.SECURITY_CONTRACTS[changed["symbol"]]


def test_contracts_report_failure_translations_apart_from_security(app_copy, capsys, monkeypatch):
    monkeypatch.setattr(contracts, "TRANSLATION_CONTRACTS", {"app.integrations.provider.translated": "0" * 64})
    assert main(["contracts", "--root", str(app_copy)]) == 1
    out = capsys.readouterr().out
    assert " missing  app.integrations.provider.translated (failure translation)" in out
    assert "update TRANSLATION_CONTRACTS" in out
    assert "Security guarantees are withheld" not in out


def test_same_module_logger_is_modeled(app_copy):
    unresolved = Project(app_copy).execution().summary()["unresolved"]
    assert not [item for item in unresolved if item["target"].startswith("logger.")]


def test_library_calls_are_not_coverage_gaps(app_copy):
    # FlowCheck models the repository, not the libraries it calls.
    append(app_copy, SERVICE, "import hashlib\n\ndef digest(data):\n    return hashlib.sha256(data)\n")
    unresolved = Project(app_copy).execution().summary()["unresolved"]
    assert not [item for item in unresolved if item["target"].startswith("hashlib.")]


def test_path_overrides_apply_only_to_matching_files(app_copy, capsys, focused_cli):
    focused_cli("FF-R3-009")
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
    assert "FF-R3-009" not in configure(base.format(match='["app/features/surveys/**"]', key="ignore"))
    assert "FF-R3-009" in configure(base.format(match='["app/integrations/**"]', key="ignore"))
    downgraded = configure(base.format(match='["app/features/**"]', key="warn"))
    assert downgraded["FF-R3-009"]["severity"] == "warning"
    excluded = configure(base.format(match='["app/features/**", "!app/features/surveys/**"]', key="warn"))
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
