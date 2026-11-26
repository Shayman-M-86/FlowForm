"""Ruff, Pyrefly and Pyright behind one explicit diagnostic allowlist.

flowcheck neither lints nor type checks: Ruff and Pyrefly run on their own
(see the root ``pyproject.toml``). It consumes only the provider diagnostics
declared below, each mapped to a root cause; anything else a provider prints
is dropped. Each kind of finding has one owner: Pyrefly reports what it can,
and Pyright runs only for the redundancy checks Pyrefly has no equivalent for.

Adding a provider diagnostic is one ``ALLOWLIST`` entry; the provider's
configuration, parsing, suppressions and documentation follow from it.
"""

import json
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astroid import nodes
from complexipy import code_complexity

from flowcheck import registry
from flowcheck.model import Diagnostic
from flowcheck.project import Project
from flowcheck.registry import METRICS, Rule


def provided(provider: str, code: str, root_cause: str, detection: str) -> Rule:
    return registry.rule(
        f"{provider}/{code}",
        root_cause=root_cause,
        severity="warning",
        confidence="confirmed",
        kind="provider",
        detection=detection,
        message=f"{provider} {code}",  # the provider's own message is reported
        suggestion=SUGGESTIONS[root_cause],
    )


SUGGESTIONS = {
    "R5": "Rely on the guarantee the type system already establishes, or correct the declared type if the check is genuinely needed.",
    "R7": "Remove the conversion; the value already has the required shape.",
    "R8": "Remove the code that cannot run or has no effect.",
}

# The allowlist -----------------------------------------------------------------
# provider -> code -> (root cause, detection). Each kind of finding has one
# owner; Pyright keeps only what Pyrefly has no equivalent for yet.

ALLOWLIST: dict[str, dict[str, tuple[str, str]]] = {
    "ruff": {
        "TRY203": ("R8", "A `try`/`except` that only re-raises"),
        "C400": ("R7", "Unnecessary generator passed to `list()`"),
        "C401": ("R7", "Unnecessary generator passed to `set()`"),
        "C402": ("R7", "Unnecessary generator passed to `dict()`"),
        "C403": ("R7", "Unnecessary list comprehension passed to `set()`"),
        "C404": ("R7", "Unnecessary list comprehension passed to `dict()`"),
        "C405": ("R7", "Unnecessary list or tuple literal passed to `set()`"),
        "C406": ("R7", "Unnecessary list or tuple literal passed to `dict()`"),
        "C408": ("R7", "Unnecessary `dict()`, `list()` or `tuple()` call"),
        "C409": ("R7", "Unnecessary literal passed to `tuple()`"),
        "C410": ("R7", "Unnecessary literal passed to `list()`"),
        "C411": ("R7", "Unnecessary `list()` around a list comprehension"),
        "C413": ("R7", "Unnecessary `list()` or `reversed()` around `sorted()`"),
        "C414": ("R7", "Unnecessary inner conversion inside another conversion"),
        "C415": ("R7", "Unnecessary subscript reversal before an ordering call"),
        "C416": ("R7", "Unnecessary comprehension that only copies its iterable"),
        "C417": ("R7", "Unnecessary `map()` with a lambda"),
        "C418": ("R7", "Unnecessary dict literal or comprehension in `dict()`"),
        "C419": ("R7", "Unnecessary list comprehension in `any()` or `all()`"),
        "C420": ("R7", "Unnecessary dict comprehension for a constant value"),
        "PERF101": ("R7", "An iterable cast to `list()` only to be iterated"),
        "PERF102": ("R7", "`.items()` iterated when only keys or values are used"),
        "PERF402": ("R7", "A list copied element by element in a loop"),
        "SIM118": ("R7", "Membership tested against `dict.keys()` instead of the dict"),
        "SIM911": ("R7", "`zip(d.keys(), d.values())` instead of `d.items()`"),
        "PIE800": ("R7", "An unnecessary `**` spread of a dict literal"),
        "PIE804": ("R7", "Keyword arguments passed through an unnecessary dict"),
        "FURB187": ("R7", "A reversed copy assigned back instead of `reverse()`"),
        "FURB192": ("R7", "A full `sorted()` only to take the min or max"),
        "PIE790": ("R8", "An unnecessary `pass` or `...` placeholder"),
        "PIE794": ("R8", "A class field defined twice"),
        "PIE807": ("R8", "A lambda that reimplements a builtin such as `list`"),
        "PIE808": ("R8", "An unnecessary `0` start passed to `range()`"),
        "RET501": ("R8", "An explicit `return None` where nothing is returned"),
        "RET504": ("R8", "A variable assigned only to be returned"),
        "SIM103": ("R8", "An `if` returning `True`/`False` instead of the condition"),
        "SIM110": ("R8", "A loop that reimplements `any()` or `all()`"),
        "SIM208": ("R8", "A double negation"),
        "SIM210": ("R8", "`True if x else False` instead of `bool(x)`"),
        "SIM211": ("R8", "`False if x else True` instead of `not x`"),
        "SIM222": ("R8", "An `or` whose result is always true"),
        "SIM223": ("R8", "An `and` whose result is always false"),
        "SIM401": ("R8", "An `if`/`else` that reimplements `dict.get()`"),
        "SIM910": ("R8", "`dict.get(key, None)` with a redundant default"),
        "FURB132": ("R8", "A membership check before `set.remove()`; use `discard()`"),
        "FURB136": ("R8", "A conditional expression reimplementing `min()`/`max()`"),
    },
    "pyrefly": {
        "redundant-cast": ("R5", "A `cast` to the type the value already has"),
        "unnecessary-type-conversion": ("R7", "`str(x)` where `x` is a `str`"),
        "unreachable": ("R8", "Code after an unconditional exit"),
        "unreachable-except-clause": ("R8", "An `except` an earlier one covers"),
    },
    "pyright": {
        "reportUnnecessaryIsInstance": ("R5", "An `isinstance` the type guarantees"),
        "reportUnnecessaryComparison": ("R5", "A comparison that is always decided"),
        "reportUnnecessaryContains": ("R5", "An `in` test that is always decided"),
        "reportAssertAlwaysTrue": ("R8", "An assertion that can never fail"),
    },
}
for provider, codes in ALLOWLIST.items():
    for code, (root_cause, detection) in codes.items():
        provided(provider, code, root_cause, detection)


# Shared parsing ----------------------------------------------------------------


def run_json(command: list[str], root: Path, allowed=(0, 1)) -> Any:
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
    project: Project,
    rule: Rule,
    path: str,
    line: int,
    column: int,
    message: str,
    suggestion: str | None = None,
) -> Diagnostic | None:
    module = project.module_of.get(path)
    if module is None:
        return None

    def span(function) -> tuple[int, int]:
        start = function.lineno or 0
        return start, function.end_lineno or start

    function = min(
        (
            function
            for function in project.modules[module].nodes_of_class(
                (nodes.FunctionDef, nodes.AsyncFunctionDef)
            )
            if span(function)[0] <= line <= span(function)[1]
        ),
        key=lambda function: span(function)[1] - span(function)[0],
        default=None,
    )
    symbol = function.qname().removeprefix(module + ".") if function else "<module>"
    source_line = project.sources[module].splitlines()[line - 1].strip()
    provider = rule.id.split("/", 1)[0]
    return Diagnostic(
        rule=rule.id,
        root_cause=rule.root_cause,
        path=path,
        line=line,
        column=column,
        symbol=symbol,
        message=message,
        evidence=(source_line,),
        severity=rule.severity,
        confidence=rule.confidence_for(rule.severity),
        suggestion=suggestion or rule.suggestion,
        anchor=source_line,
        provider=provider,
    )


def relative(project: Project, file: str) -> str | None:
    """A provider-reported file as a project path, or None outside the project."""
    path = Path(file)
    if not path.is_absolute():
        path = project.root / path
    try:
        return path.resolve().relative_to(project.root.resolve()).as_posix()
    except ValueError:
        return None


def tool_settings(project: Project, tool: str) -> dict[str, Any]:
    pyproject = project.root / "pyproject.toml"
    if not pyproject.exists():
        return {}
    return tomllib.loads(pyproject.read_text()).get("tool", {}).get(tool, {})


# Ruff --------------------------------------------------------------------------


def run_ruff(project: Project):
    # --select replaces the repository's own selection: conventional lint stays
    # with the standalone `ruff check`.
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
            "--select",
            ",".join(registry.provider_rules("ruff")),
        ],
        project.root,
    )


def parse_ruff(project: Project, result) -> list[Diagnostic]:
    allowed = registry.provider_rules("ruff")
    findings = []
    for item in result:
        rule = allowed.get(item["code"] or "")
        path = relative(project, item["filename"])
        if rule is None or path is None:
            continue
        fix = item.get("fix")
        finding = diagnostic(
            project,
            rule,
            path,
            item["location"]["row"],
            item["location"]["column"],
            item["message"],
            fix["message"] if fix else None,
        )
        if finding:
            findings.append(finding)
    return findings


# Pyrefly -----------------------------------------------------------------------


def pyrefly_environment(project: Project) -> str:
    """Pyrefly settings shared by the provider and the type server: the
    repository's import roots and the interpreter running flowcheck."""
    search = tool_settings(project, "pyrefly").get("search-path", ["."])
    # JSON strings and arrays are valid TOML values.
    return "\n".join(
        [
            f"search-path = {json.dumps([str(project.root / item) for item in search])}",
            f"python-interpreter-path = {json.dumps(sys.executable)}",
            "",
        ]
    )


def pyrefly_configuration(project: Project) -> str:
    """The shared environment, checking app/ with only the allowlisted kinds."""
    errors = dict.fromkeys(registry.provider_rules("pyrefly"), "warn")
    return "\n".join(
        [
            # Absolute includes: Pyrefly resolves them against the config's
            # directory, and directory arguments only select files of their own
            # project.
            f"project-includes = {json.dumps([str(project.root / 'app')])}",
            pyrefly_environment(project),
            "[errors]",
            *(
                f"{json.dumps(kind)} = {json.dumps(level)}"
                for kind, level in errors.items()
            ),
            "",
        ]
    )


def run_pyrefly(project: Project):
    with tempfile.TemporaryDirectory(prefix="flowcheck-pyrefly-") as temporary:
        config = Path(temporary) / "pyrefly.toml"
        config.write_text(pyrefly_configuration(project))
        return run_json(
            [
                sys.executable,
                "-m",
                "pyrefly",
                "check",
                "--config",
                str(config),
                "--output-format",
                "json",
                "--summary=none",
            ],
            project.root,
        )


def parse_pyrefly(project: Project, result) -> list[Diagnostic]:
    allowed = registry.provider_rules("pyrefly")
    findings = []
    for item in result["errors"]:
        rule = allowed.get(item["name"])
        path = relative(project, item["path"])
        if rule is None or path is None:
            continue
        finding = diagnostic(
            project, rule, path, item["line"], item["column"], item["description"]
        )
        if finding:
            findings.append(finding)
    return findings


# Pyright -----------------------------------------------------------------------


def pyright_configuration(project: Project) -> dict[str, Any]:
    """The repository's environment settings, with only the allowlist reported."""
    configuration: dict[str, Any] = dict(tool_settings(project, "pyright"))
    config_path = project.root / "pyrightconfig.json"
    if config_path.exists():
        # Pyright also accepts JSONC; keep the original as an extends target.
        configuration = {"extends": str(config_path)}
    configuration.update(
        {
            "include": [str(project.root / "app")],
            "pythonVersion": "3.14",
            "extraPaths": [str(project.root)],
            # Type errors belong to the standalone type checker.
            "typeCheckingMode": "off",
            **dict.fromkeys(registry.provider_rules("pyright"), "warning"),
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


def run_pyright(project: Project):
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


def parse_pyright(project: Project, result) -> list[Diagnostic]:
    if not result["summary"]["filesAnalyzed"]:
        raise ValueError(
            "Pyright analysed no files; refusing to report a clean result."
        )
    allowed = registry.provider_rules("pyright")
    findings = []
    for item in result["generalDiagnostics"]:
        rule = allowed.get(item.get("rule", ""))
        path = relative(project, item["file"])
        if rule is None or path is None:
            continue
        start = item["range"]["start"]
        finding = diagnostic(
            project,
            rule,
            path,
            start["line"] + 1,
            start["character"] + 1,
            item["message"],
        )
        if finding:
            findings.append(finding)
    return findings


# Running a provider only spawns a subprocess, so runs may overlap; parsing
# touches Astroid trees and stays on the calling thread.
PROVIDERS: dict[
    str, tuple[Callable[[Project], Any], Callable[..., list[Diagnostic]]]
] = {
    "ruff": (run_ruff, parse_ruff),
    "pyrefly": (run_pyrefly, parse_pyrefly),
    "pyright": (run_pyright, parse_pyright),
}


def collect(name: str, project: Project) -> list[Diagnostic]:
    run, parse = PROVIDERS[name]
    return parse(project, run(project))


def metrics(
    project: Project, findings: list[Diagnostic], paths: set[str]
) -> dict[str, int]:
    """Cognitive complexity plus the registry's root-cause counts."""
    scoped = [d for d in findings if d.path in paths]
    return {
        "cognitive_complexity": sum(
            code_complexity(project.sources[module]).complexity
            for module, path in project.paths.items()
            if path in paths
        ),
        **{
            name: sum(d.root_cause in causes for d in scoped)
            for name, causes in METRICS.items()
        },
    }
