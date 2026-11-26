"""Independent providers retain ownership of lint, types and complexity."""

import json
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from astroid import nodes
from complexipy import code_complexity

from flowcheck.model import Diagnostic
from flowcheck.project import Project


def run_json(command: list[str], root: Path, allowed=(0, 1)) -> dict | list:
    completed = subprocess.run(
        command, cwd=root, capture_output=True, text=True, timeout=180
    )
    if completed.returncode not in allowed:
        raise ValueError(
            f"Provider failed ({command[2]}): "
            f"{completed.stderr.strip() or completed.stdout.strip()}"
        )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Provider did not return JSON: {command[2]}") from exc


def diagnostic(
    project, provider, rule, path, line, column, message, severity, suggestion
):
    module = project.module_of.get(path)
    if module is None:
        return None
    function = min(
        (
            function
            for function in project.modules[module].nodes_of_class(
                (nodes.FunctionDef, nodes.AsyncFunctionDef)
            )
            if function.lineno <= line <= (function.end_lineno or function.lineno)
        ),
        key=lambda function: (function.end_lineno or function.lineno) - function.lineno,
        default=None,
    )
    symbol = function.qname().removeprefix(module + ".") if function else "<module>"
    source_line = project.sources[module].splitlines()[line - 1].strip()
    root_cause = None
    if provider == "ruff":
        if rule == "TRY203":
            root_cause = "R8"
        elif rule.startswith("C4"):
            root_cause = "R7"
    elif rule in {
        "reportUnnecessaryIsInstance",
        "reportUnnecessaryComparison",
        "reportUnnecessaryCast",
    }:
        root_cause = "R5"
    elif rule == "reportUnreachable":
        root_cause = "R8"
    return Diagnostic(
        rule=f"{provider}/{rule}",
        root_cause=root_cause,
        path=path,
        line=line,
        column=column,
        symbol=symbol,
        message=message,
        evidence=(source_line,),
        severity=severity,
        confidence="confirmed",
        suggestion=suggestion,
        anchor=source_line,
        provider=provider,
    )


# flowcheck adds these to the repository's own Ruff selection. They point at
# R7/R8 smells, so they are reported as warnings rather than blocking errors;
# the repository's configured selection keeps Ruff's normal error status.
EXTENDED_RUFF = ("C4", "PIE", "TRY203")


def run_lint(project: Project):
    return run_json(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "app",
            "--no-cache",
            "--output-format",
            "json",
            "--extend-select",
            ",".join(EXTENDED_RUFF),
        ],
        project.root,
    )


def parse_lint(project: Project, result) -> list[Diagnostic]:
    findings = []
    for item in result:
        path = Path(item["filename"]).relative_to(project.root).as_posix()
        fix = item.get("fix")
        code = item["code"] or ""
        finding = diagnostic(
            project,
            "ruff",
            code,
            path,
            item["location"]["row"],
            item["location"]["column"],
            item["message"],
            "warning" if code.startswith(EXTENDED_RUFF) else "error",
            fix["message"]
            if fix
            else "Resolve the conventional lint violation reported by Ruff.",
        )
        if finding:
            findings.append(finding)
    return findings


def pyright_configuration(project: Project) -> dict[str, Any]:
    configuration: dict[str, Any] = {}
    pyproject = project.root / "pyproject.toml"
    if pyproject.exists():
        configuration.update(
            tomllib.loads(pyproject.read_text()).get("tool", {}).get("pyright", {})
        )
    config_path = project.root / "pyrightconfig.json"
    if config_path.exists():
        # Pyright also accepts JSONC; keep the original as an extends target.
        configuration = {"extends": str(config_path)}
    configuration.update(
        {
            "include": [str(project.root / "app")],
            "pythonVersion": "3.14",
            "extraPaths": [str(project.root)],
            "reportUnnecessaryIsInstance": "warning",
            "reportUnnecessaryComparison": "warning",
            "reportUnnecessaryCast": "warning",
            "reportUnreachable": "warning",
            # Both snapshots use the environment running flowcheck. Explicit venv
            # paths also work when a sandbox prevents Node querying the interpreter.
            "venvPath": str(Path(sys.prefix).parent),
            "venv": Path(sys.prefix).name,
        }
    )
    # A config located in /tmp needs absolute project-relative paths.
    for key in ("include", "exclude", "ignore", "extraPaths", "strict"):
        if key in configuration:
            configuration[key] = [
                str(project.root / item) for item in configuration[key]
            ]
    if "extends" in configuration:
        configuration["extends"] = str(project.root / configuration["extends"])
    if "venvPath" in configuration:
        configuration["venvPath"] = str(project.root / configuration["venvPath"])
    for environment in configuration.get("executionEnvironments", []):
        environment["root"] = str(project.root / environment["root"])
        if "extraPaths" in environment:
            environment["extraPaths"] = [
                str(project.root / item) for item in environment["extraPaths"]
            ]
    return configuration


def run_types(project: Project):
    configuration = pyright_configuration(project)
    with tempfile.TemporaryDirectory(prefix="flowcheck-pyright-") as temporary:
        config = Path(temporary) / "pyrightconfig.json"
        config.write_text(json.dumps(configuration))
        return run_json(
            [
                sys.executable,
                "-m",
                "pyright",
                "--outputjson",
                "--pythonpath",
                sys.executable,
                "--project",
                str(config),
                str(project.root / "app"),
            ],
            project.root,
        )


def parse_types(project: Project, result) -> list[Diagnostic]:
    if not result["summary"]["filesAnalyzed"]:
        raise ValueError(
            "Pyright analysed no files; refusing to report a clean result."
        )
    findings = []
    for item in result["generalDiagnostics"]:
        try:
            path = Path(item["file"]).relative_to(project.root).as_posix()
        except ValueError:
            continue
        start = item["range"]["start"]
        finding = diagnostic(
            project,
            "pyright",
            item.get("rule", "typeError"),
            path,
            start["line"] + 1,
            start["character"] + 1,
            item["message"],
            item["severity"],
            "Correct the typed contract or remove the redundant check after reviewing its boundary guarantees.",
        )
        if finding:
            findings.append(finding)
    return findings


# Running a provider only spawns a subprocess, so runs may overlap; parsing
# touches Astroid trees and stays on the calling thread.
PROVIDERS = {"ruff": (run_lint, parse_lint), "pyright": (run_types, parse_types)}


def lint(project: Project) -> list[Diagnostic]:
    return parse_lint(project, run_lint(project))


def types(project: Project) -> list[Diagnostic]:
    return parse_types(project, run_types(project))


def metrics(
    project: Project, findings: list[Diagnostic], paths: set[str]
) -> dict[str, int]:
    return {
        "cognitive_complexity": sum(
            code_complexity(project.sources[module]).complexity
            for module, path in project.paths.items()
            if path in paths
        ),
        "redundant_operations": sum(
            d.root_cause == "R6" for d in findings if d.path in paths
        ),
        "architectural_violations": sum(
            d.root_cause == "R3" for d in findings if d.path in paths
        ),
        "potentially_unnecessary_abstractions": sum(
            d.root_cause == "R1" for d in findings if d.path in paths
        ),
    }
