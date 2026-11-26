import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path
from typing import Any

from flowcheck import git, policy, providers, registry, rules
from flowcheck.model import Diagnostic, ordered
from flowcheck.project import Project
from flowcheck.semantic.contracts import contract_status

CONTRACTS_FILE = "packages/flowcheck/src/flowcheck/semantic/contracts.py"
TABLE_HEADER = (
    "| Rule | Root cause | Detection | Severity |",
    "| --- | --- | --- | --- |",
)


def analyse_all(
    roots: list[Path], selected: list[str]
) -> list[tuple[Project, list[Diagnostic], list[Diagnostic]]]:
    """Analyse each root; provider subprocesses for all roots run concurrently.

    Projects are built one at a time because Grimp discovery temporarily changes
    sys.path. Provider runs only spawn subprocesses, so they overlap with each
    other and with the in-process rules; their output is parsed here.
    """
    projects = [Project(root) for root in roots]
    for project in projects:  # type servers warm up alongside the providers
        project.types.prepare()
    policies = [policy.load(root) for root in roots]
    with ThreadPoolExecutor(max_workers=max(1, len(roots) * len(selected))) as pool:
        runs = [
            [(name, pool.submit(providers.PROVIDERS[name][0], p)) for name in selected]
            for p in projects
        ]
        results = []
        for project, configured, jobs in zip(projects, policies, runs):
            try:
                findings = rules.analyse(project)
            finally:
                project.close()  # the type server is only needed by the rules
            for name, job in jobs:
                findings.extend(providers.PROVIDERS[name][1](project, job.result()))
            findings, suppressed = policy.apply(project, findings, configured, selected)
            results.append((project, ordered(findings), suppressed))
    return results


def analyse(root: Path, selected: list[str]):
    project, findings, _ = analyse_all([root], selected)[0]
    return project, findings


def report(
    root: Path, command: str, base: str, selected: list[str]
) -> tuple[dict, int]:
    if command == "rules":
        return {
            "schema_version": 1,
            "command": "rules",
            "rules": [item.to_dict() for item in registry.rules().values()],
        }, 0
    if command == "graph":
        return {
            "schema_version": 1,
            "command": "graph",
            **Project(root).execution().to_dict(),
        }, 0
    if command == "contracts":
        contracts = contract_status(Project(root))
        return {
            "schema_version": 1,
            "command": "contracts",
            "contracts": contracts,
        }, int(any(row["status"] != "reviewed" for row in contracts))
    result: dict[str, Any] = {
        "schema_version": 1,
        "command": command,
        "providers": {
            name: version(name)
            for name in ["astroid", "grimp", "complexipy", *selected]
        },
    }
    if command == "check":
        [(project, findings, suppressed)] = analyse_all([root], selected)
        result["diagnostics"] = [finding.to_dict() for finding in findings]
        result["suppressed"] = len(suppressed)
        result["scope"] = sorted(project.paths.values())
        result["metrics"] = providers.metrics(project, findings, set(result["scope"]))
        result["semantic_analysis"] = project.execution().summary()
        return result, int(any(finding.severity == "error" for finding in findings))
    revision = git.resolve_base(root, base)
    with tempfile.TemporaryDirectory(prefix="flowcheck-baseline-") as temporary:
        baseline_root = Path(temporary) / "before"
        current_root = Path(temporary) / "after"
        git.snapshot(root, revision, baseline_root)
        git.snapshot_worktree(root, current_root)
        (project, findings, suppressed), (baseline, old_findings, _) = analyse_all(
            [current_root, baseline_root], selected
        )
        changes = git.changed_paths(baseline, project)
        if changes & git.CONFIGS:
            scope = set(baseline.paths.values()) | set(project.paths.values())
        else:
            scope = baseline.affected(changes) | project.affected(changes) | changes
        old_findings = [finding for finding in old_findings if finding.path in scope]
        findings = [finding for finding in findings if finding.path in scope]
        comparison = git.compare(old_findings, findings, git.rename_map(root, revision))
        before = providers.metrics(baseline, old_findings, scope)
        after = providers.metrics(project, findings, scope)
        semantic = {
            "before": baseline.execution().summary(),
            "after": project.execution().summary(),
        }
    result.update(
        {
            "base": revision,
            "changed_paths": sorted(changes),
            "scope": sorted(scope),
            "diagnostics": {
                status: [finding.to_dict() for finding in group]
                for status, group in comparison.items()
            },
            "suppressed": sum(finding.path in scope for finding in suppressed),
            "metrics": {
                key: {
                    "before": value,
                    "after": after[key],
                    "change": after[key] - value,
                }
                for key, value in before.items()
            },
            "semantic_analysis": semantic,
        }
    )
    return result, int(
        any(finding.severity == "error" for finding in comparison["introduced"])
    )


def display(result: dict) -> None:
    if result["command"] == "rules":
        for line in (*TABLE_HEADER, *registry.documentation_table()):
            print(line)
        print()
        for line in (*TABLE_HEADER, *registry.documentation_table(provider=True)):
            print(line)
        return
    if result["command"] == "graph":
        for entry in result["entries"]:
            print(
                f"{entry['phase']}: {entry['symbol']} [{entry['lifetime']}] {entry['path']}"
            )
        print(
            f"{result['call_edges']} call edges; {len(result['unresolved'])} unresolved sites"
        )
        return
    if result["command"] == "contracts":
        for row in result["contracts"]:
            print(f"{row['status']:>8}  {row['symbol']}")
            if row["status"] == "changed":
                print(f'          "{row["symbol"]}": "{row["current"]}",')
        if any(row["status"] != "reviewed" for row in result["contracts"]):
            print(
                "Security guarantees are withheld for changed contracts. After reviewing "
                f"the new implementation, update SECURITY_CONTRACTS in {CONTRACTS_FILE}."
            )
        return
    groups = result["diagnostics"]
    if isinstance(groups, list):
        groups = {"findings": groups}
    for status, findings in groups.items():
        for finding in findings:
            print(
                f"{finding['path']}:{finding['line']}:{finding['column']}: "
                f"{finding['severity']} {finding['rule']} "
                f"[{status}; {finding['confidence']}; {finding['root_cause'] or 'conventional'}] "
                f"{finding['message']}"
            )
            for evidence in finding["evidence"]:
                print(f"  Evidence: {evidence}")
            print(f"  Action: {finding['suggestion']}")
    summary = [f"{len(findings)} {status}" for status, findings in groups.items()]
    if result.get("suppressed"):
        summary.append(f"{result['suppressed']} suppressed")
    print("; ".join(summary))
    for name, value in result["metrics"].items():
        if isinstance(value, dict):
            print(
                f"{name}: {value['before']} -> {value['after']} ({value['change']:+d})"
            )
        else:
            print(f"{name}: {value}")
    semantic = result.get("semantic_analysis", {})
    current = semantic.get("after", semantic)
    if current and not current["complete"]:
        print(
            f"Semantic coverage: {len(current['unresolved'])} unresolved sites; inspect with flowcheck graph --format json"
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Architecture-aware static analysis for FlowForm"
    )
    parser.add_argument(
        "command", choices=["check", "diff", "graph", "contracts", "rules"]
    )
    parser.add_argument(
        "--base", default="HEAD", help="Compare against this commit (diff only)"
    )
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="FlowForm repository root"
    )
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument(
        "--providers",
        default=",".join(providers.PROVIDERS),
        help=f"Allowlisted provider diagnostics: {','.join(providers.PROVIDERS)} "
        "or a subset (none for flowcheck rules only)",
    )
    arguments = parser.parse_args(argv)
    selected = list(dict.fromkeys(arguments.providers.split(",")))
    if selected == ["none"]:
        selected = []
    if unknown := set(selected) - set(providers.PROVIDERS):
        parser.error(
            f"unknown providers {sorted(unknown)}; choose from {list(providers.PROVIDERS)} or none"
        )
    try:
        result, exit_code = report(
            arguments.root.resolve(), arguments.command, arguments.base, selected
        )
    except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
        if arguments.format == "json":
            print(json.dumps({"schema_version": 1, "error": str(exc)}))
        else:
            print(f"flowcheck: {exc}", file=sys.stderr)
        return 2
    if arguments.format == "json":
        print(json.dumps(result, indent=2))
    else:
        display(result)
    return exit_code
