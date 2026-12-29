import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from importlib.metadata import version
from pathlib import Path
from typing import Any

from flowcheck import architecture as a
from flowcheck import (
    behaviour,
    constraints,
    dimensions,
    files,
    flows,
    git,
    hotspots,
    incremental,
    locality,
    policy,
    providers,
    registry,
    rules,
    timing,
    visual,
)
from flowcheck.checks import declared
from flowcheck.graphs import runtime_imports
from flowcheck.model import Diagnostic, ordered
from flowcheck.project import Project, analysis_root
from flowcheck.semantic.contracts import contract_status

CONTRACTS_FILE = "../tools/flowcheck/src/flowcheck/semantic/contracts.py"
TABLE_HEADER = (
    "| Rule | Root cause | Detection | Applies to | Severity |",
    "| --- | --- | --- | --- | --- |",
)


def analyse_all(
    roots: list[Path],
    selected: list[str],
    labels: list[str] | None = None,
    suggestions: bool = False,
    only: frozenset[str] | None = None,
    model=None,
) -> list[tuple[Project, list[Diagnostic], list[Diagnostic]]]:
    """Start providers immediately; construct and analyse snapshots sequentially.
    ``only`` limits flowcheck's own rules to these ids (providers still run).

    Provider runners need only a root and configuration, so their subprocesses
    overlap project parsing. Astroid and Grimp stay on the calling thread.
    """
    labels = labels or (["current"] if len(roots) == 1 else ["after", "before", *(f"snapshot-{i + 1}" for i in range(2, len(roots)))])

    def run_provider(name, root):
        with timing.measure(f"provider.{name}.run"):
            return providers.PROVIDERS[name][0](root)

    with ThreadPoolExecutor(max_workers=max(1, len(roots) * len(selected))) as pool, ExitStack() as cleanup:
        runs = []
        for root, label in zip(roots, labels, strict=True):
            with timing.snapshot(label):
                runs.append([(name, pool.submit(copy_context().run, run_provider, name, root)) for name in selected])
        projects = []
        for root, label in zip(roots, labels, strict=True):
            with timing.snapshot(label):
                project = Project(root, model=model) if model is not None else Project(root)
                cleanup.callback(project.close)
                if only is None and model is None:  # planned rules start the type server on demand
                    project.types.prepare()
                projects.append(project)
        results = []
        for project, jobs, label in zip(projects, runs, labels, strict=True):
            with timing.snapshot(label):
                with timing.measure("policy.load"):
                    configured = policy.load(project.root)
                try:
                    findings = rules.analyse(project, only)
                finally:
                    project.close()
                for name, job in jobs:
                    with timing.measure(f"provider.{name}.wait"):
                        raw = job.result()
                    with timing.measure(f"provider.{name}.parse"):
                        findings.extend(providers.PROVIDERS[name][1](project, raw))
                with timing.measure("policy.apply"):
                    findings, suppressed = policy.apply(project, findings, configured, selected, only)
                # Suggestions are a separate channel: never findings, never a failure.
                findings = [f for f in findings if (f.severity == "suggestion") == suggestions]
                results.append((project, ordered(findings), suppressed))
        return results


def analyse(root: Path, selected: list[str]):
    project, findings, _ = analyse_all([root], selected)[0]
    return project, findings


def report(
    root: Path,
    command: str,
    base: str,
    selected: list[str],
    output: Path = Path("flowcheck-graph.html"),
    sort: str = "complexity",
    location: str | None = None,
    timings: bool = False,
    category: str = "",
    confidence: str = "",
    suggestions: bool = False,
    staged: bool = False,
    incremental_check: bool = False,
    full: bool = False,
) -> tuple[dict, int]:
    with timing.collect(timings) as measured:
        if command == "check" and incremental_check:
            result, code = incremental.check(root, selected, analyse_all, check_result, full=full)
        elif command == "suggest":
            result, code = suggest(root, selected, category, confidence)
        else:
            result, code = _report(root, command, base, selected, output, sort, location, suggestions, staged)
    if measured is not None:
        result["timings"] = measured.to_dict()
    return result, code


def check_result(project, findings, suppressed, selected):
    from flowcheck.io_paths import routes  # noqa: PLC0415 - editor view built from this snapshot

    result: dict[str, Any] = {
        "schema_version": 1,
        "command": "check",
        "providers": {name: version(name) for name in ["astroid", "grimp", "complexipy", *selected]},
        "diagnostics": [finding.to_dict() for finding in findings],
        "suppressed": len(suppressed),
        "scope": sorted(project.paths.values()),
    }
    with timing.measure("report.metrics"):
        result["metrics"] = providers.metrics(project, findings, set(result["scope"]))
    result["semantic_analysis"] = project.execution().summary()
    result["route_paths"] = routes(project)
    return result, int(any(finding.severity == "error" for finding in findings))


CONFIDENCE = ("high", "medium", "low")


def category_of(rule_id: str) -> str:
    """A finding's category when it has no root cause (complexity, modernisation, ...)."""
    known = registry.rules().get(rule_id)
    return known.category if known else "conventional"


def suggest(root: Path, selected: list[str], category: str, confidence: str) -> tuple[dict, int]:
    """Improvements worth considering, never failures: rules with severity
    "suggestion", filtered by category and by the least confidence wanted."""
    [(project, found, suppressed)] = analyse_all([root], selected, suggestions=True)
    known = registry.rules()
    if category:
        found = [f for f in found if f.rule in known and known[f.rule].category == category]
    if confidence:
        allowed = CONFIDENCE[: CONFIDENCE.index(confidence) + 1]
        found = [f for f in found if f.confidence in allowed]
    return {
        "schema_version": 1,
        "command": "suggest",
        "diagnostics": {"suggestions": [f.to_dict() for f in found]},
        "suppressed": len(suppressed),
    }, 0


def _report(
    root: Path,
    command: str,
    base: str,
    selected: list[str],
    output: Path,
    sort: str,
    location: str | None,
    suggestions: bool = False,
    staged: bool = False,
) -> tuple[dict, int]:
    if command == "rules":
        return {
            "schema_version": 1,
            "command": "rules",
            "rules": [item.to_dict() for item in registry.rules().values()],
        }, 0
    if command == "files":
        [(project, findings, _)] = analyse_all([root], selected)
        rows = files.measure(project, runtime_imports(project), findings)
        rows.sort(key=lambda row: (-(row[sort] or 0), row["path"]))
        return {
            "schema_version": 1,
            "command": "files",
            "sort": sort,
            "files": rows,
        }, 0
    if command == "hotspots":
        [(project, findings, _)] = analyse_all([root], selected)
        return {
            "schema_version": 1,
            "command": "hotspots",
            **hotspots.report(project, findings),
        }, 0
    if command == "dimensions":
        project = Project(root)
        try:
            found = dimensions.profiles(project)
            if location:
                path, _, line = location.partition(":")
                module = project.module_of.get(path)
                found = {
                    name: item
                    for name, item in found.items()
                    if module
                    and name.startswith(f"{module}.")
                    and (not line or project.functions[name].fromlineno <= int(line) <= (project.functions[name].tolineno or 0))
                }
            rows = [item.to_dict() for item in found.values()]
        finally:
            project.close()
        return {"schema_version": 1, "command": "dimensions", "dimensions": list(dimensions.DIMENSIONS), "functions": rows}, 0
    if command == "complexity":
        [(project, findings, _)] = analyse_all([root], selected)
        measured = behaviour.measure(project, findings)
        for key in ("behaviours", "functions"):
            measured[key].sort(key=lambda row: -row["score"])
        return {"schema_version": 1, "command": "complexity", **measured}, 0
    if command == "flow":
        return {"schema_version": 1, "command": "flow", **explain(root, location)}, 0
    if command == "architecture":
        project = Project(root)
        rules = []
        for spec in declared.DECLARED:
            items = []
            for item in spec.constraints:
                selection = constraints.select(item, project.paths.values())
                items.append(
                    {
                        "target": list(item.target),
                        "files": len(selection.captures),
                        "groups": sorted(selection.groups) if item.group_by else [],
                        "primitives": sorted(
                            key
                            for key, value in vars(item).items()
                            if key not in {"target", "message", "suggestion"} and value not in (None, (), False, "")
                        ),
                    }
                )
            rules.append({"rule": spec.id, "severity": spec.severity, "constraints": items})
        return {
            "schema_version": 1,
            "command": "architecture",
            "file": a.ARCHITECTURE_FILE,
            "rules": rules,
        }, 0
    if command == "locality":
        project = Project(root)
        return {
            "schema_version": 1,
            "command": "locality",
            **locality.report(project, runtime_imports(project)),
        }, 0
    if command == "visualize":
        [(project, findings, _)] = analyse_all([root], selected)
        output.write_text(visual.render(visual.build(project, findings)), encoding="utf-8")
        return {
            "schema_version": 1,
            "command": "visualize",
            "output": str(output.resolve()),
            "findings": len(findings),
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
        "providers": {name: version(name) for name in ["astroid", "grimp", "complexipy", *selected]},
    }
    if command == "check":
        [(project, findings, suppressed)] = analyse_all([root], selected)
        return check_result(project, findings, suppressed, selected)
    with timing.measure("git.resolve_base"):
        revision = git.resolve_base(root, base)
    with tempfile.TemporaryDirectory(prefix="flowcheck-baseline-") as temporary:
        baseline_root = Path(temporary) / "before"
        current_root = Path(temporary) / "after"
        with timing.snapshot("before"), timing.measure("git.snapshot"):
            git.snapshot(root, revision, baseline_root)
        with timing.snapshot("after"), timing.measure("git.snapshot"):
            if staged:
                git.snapshot(root, None, current_root)
            else:
                git.snapshot_worktree(root, current_root)
        with timing.measure("git.compare_inputs"):
            identical = git.same_inputs(current_root, baseline_root)
        if identical:
            [(project, findings, suppressed)] = analyse_all([current_root], selected, labels=["after"], suggestions=suggestions)
            baseline, old_findings = project, list(findings)
            with timing.snapshot("before"), timing.measure("analysis.reused"):
                pass
        else:
            (project, findings, suppressed), (baseline, old_findings, _) = analyse_all(
                [current_root, baseline_root], selected, suggestions=suggestions
            )
        changes = git.changed_paths(baseline, project)
        if changes & git.CONFIGS:
            scope = set(baseline.paths.values()) | set(project.paths.values())
        else:
            scope = baseline.affected(changes) | project.affected(changes) | changes
        old_findings = [finding for finding in old_findings if finding.path in scope]
        findings = [finding for finding in findings if finding.path in scope]
        comparison = git.compare(old_findings, findings, git.rename_map(root, revision, staged=staged))
        with timing.snapshot("before"), timing.measure("report.metrics"):
            before = providers.metrics(baseline, old_findings, scope)
            before_semantic = baseline.execution().summary()
        with timing.snapshot("after"), timing.measure("report.metrics"):
            after = providers.metrics(project, findings, scope)
            after_semantic = project.execution().summary()
        semantic = {"before": before_semantic, "after": after_semantic}
    result.update(
        {
            "base": revision,
            "changed_paths": sorted(changes),
            "scope": sorted(scope),
            "diagnostics": {status: [finding.to_dict() for finding in group] for status, group in comparison.items()},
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
    return result, int(any(finding.severity == "error" for finding in comparison["introduced"]))


def explain(root: Path, location: str | None) -> dict:
    """Provenance of every point at FILE:LINE (see flows.py)."""
    path, _, line = (location or "").rpartition(":")
    if not path or not line.isdigit():
        raise ValueError("flow needs FILE:LINE, e.g. flowcheck flow app/api/errors.py:72")
    if Path(path).is_absolute():
        path = Path(path).resolve().relative_to(root).as_posix()
    path = path.removeprefix("backend/")
    project = Project(root)
    try:
        graph = flows.Flows(project, project.types)
        found = graph.points(path, int(line))
        if not found:
            raise ValueError(f"{location}: no values, calls or conditions on this line")

        def described(points):
            return [point.describe() for point in sorted(points)]

        return {
            "location": location,
            "points": [
                {
                    "point": point.describe(),
                    "kind": point.kind,
                    "code": graph.graph.nodes[point]["code"],
                    "sources": described(graph.sources(point)),
                    "guards": [guard.describe() for guard in graph.guards(point)],
                    "origins": described(graph.origins(point)),
                    "affects": described(graph.affects(point)),
                }
                for point in found
            ],
        }
    finally:
        project.close()


def display_flow(result: dict) -> None:
    for item in result["points"]:
        print(f"{item['point']}\n  {item['code']}")
        for title, key in (
            ("Comes from", "sources"),
            ("Runs only if", "guards"),
            ("Affects", "affects"),
        ):
            if item[key]:
                print(f"  {title}:")
                for text in item[key]:
                    print(f"    {text}")
        print(f"  ({len(item['origins'])} points in its backward slice; --format json lists them)\n")


def display_hotspots(result: dict) -> None:
    def cell(row, name, limits):
        value = row["metrics"][name]
        mark = "!" if name in row["over"] else "~" if name in row["near"] else " "
        return f"{value:>{max(len(name), 3)}}{mark}"

    for unit, extra in (("behaviours", ()), ("functions", ("findings",)), ("classes", ()), ("files", ("findings", "changes"))):
        limits = result["limits"][unit]
        rows = [row for row in result[unit] if row["over"] or row["near"]][:15]
        if not rows:
            print(f"No {unit} near any limit.\n")
            continue
        width = max(len(row["name"]) for row in rows)
        names = list(limits)
        print(f"{unit.capitalize()} (marked: ! at or over the limit, ~ within 75%)")
        print(
            f"{'':{width}}  load over assessment  "
            + " ".join(f"{name:>{max(len(name), 3)}} " for name in names)
            + " "
            + " ".join(f"{name:>8}" for name in extra)
        )
        print(f"{'limit':>{width}}                        " + " ".join(f"{limits[name]:>{max(len(name), 3)}} " for name in names))
        for row in rows:
            flag = "*" if row["hotspot"] else " "
            assessment = "hotspot" if row["hotspot"] else "warning" if row["actionable"] else "advisory" if row["over"] else "near"
            print(
                f"{row['name']:{width}} {row['load']:5.2f} {len(row['over']):3}{flag} {assessment:<10}  "
                + " ".join(cell(row, name, limits) for name in names)
                + " "
                + " ".join(f"{row[name]:>8}" for name in extra)
                + (f"  region {row['region']['start']}-{row['region']['end']}" if row.get("region") else "")
            )
            if row.get("decisions_detail") and "decisions" in row["over"] + row["near"]:
                print(f"{'':{width}}   {row['decided'].rsplit('.', 1)[-1]}'s class is decided {len(row['decisions_detail'])} times:")
                for decision in row["decisions_detail"]:
                    print(f"{'':{width}}     {decision}")
            if row.get("setup_detail") and "setup" in row["over"] + row["near"]:
                print(f"{'':{width}}   wired up by: {', '.join(item.rsplit('.', 1)[-1] for item in row['setup_detail'])}")
        print()
    hot = [row["name"] for unit in ("behaviours", "functions", "classes", "files") for row in result[unit] if row["hotspot"]]
    print(
        f"{len(hot)} hotspots (* over the limit in {result['categories']}+ independent signals; "
        "FF-C-006/FF-C-002/FF-C-011/FF-C-003 report them). Limits: [tool.flowcheck.hotspots] in pyproject.toml. "
        "load: value/limit, taking the strongest related measurement for functions and behaviours. "
        "Modest excess in one function/behaviour signal is advisory; warnings need two signals or 1.5x excess. "
        "findings and changes (commits in 90 days) never count. "
        "region: the lines where a function's complexity is most concentrated."
    )


def display_dimensions(result: dict) -> None:
    rows = sorted(result["functions"], key=lambda row: -sum(row["values"].values()))
    shown = (
        rows
        if len(rows) <= 12
        else [row for row in rows if any(row["detail"].get(key) for key in ("captured", "exposed", "inline", "global_writes"))][:12]
    )
    for row in shown:
        print(row["function"])
        for dimension, values in row["vector"].items():
            parts = "  ".join(
                f"{name} {value}" + (f" (line {row['where'][name]})" if value and name in row["where"] else "") for name, value in values.items()
            )
            print(f"  {dimension:<16} {parts}")
        for name, items in row["detail"].items():
            if items:
                print(f"  {'':16} {name}: {'; '.join(items)}")
        print()
    print(
        "Each dimension is measured on its own, at the scope where it exists, and never summed: "
        "visual (expressions), structural (statements), configurational (constructions and global state), "
        "contextual (captured and live values), lifecycle (releases), behavioural (deferred code and roles). "
        "Pass a path or path:line to see one file or function."
    )


def display_complexity(result: dict) -> None:
    columns = (
        ("score", "score"),
        ("functions", "fns"),
        ("function_score", "fnscore"),
        ("files", "files"),
        ("cognitive", "cplx"),
        ("conditions", "cond"),
        ("validation", "valid"),
        ("depth", "depth"),
        ("mechanisms", "mech"),
        ("findings", "find"),
        ("shape", "shape"),
    )
    header = " ".join(f"{label:>5}" for _, label in columns)
    for title, key, name in (
        ("Behaviours", "behaviours", "behaviour"),
        ("Functions by everything they reach (top 15)", "functions", "function"),
    ):
        rows = result[key] if key == "behaviours" else result[key][:15]
        width = max(len(row[name]) for row in rows)
        print(f"{title}\n{'':{width}}  {header}")
        for row in rows:
            values = " ".join(f"{row[k]:>5}" for k, _ in columns)
            print(f"{row[name]:{width}}  {values}")
            if key == "behaviours" and row.get("contracts"):
                print(f"{'':{width}}  relies on reviewed: {', '.join(row['contracts'])} (one function, file and mechanism each)")
        print()
    print(
        "score = cplx + cond + 2*(fnscore-1) + 3*(files-1) + 4*(mech-1) + 2*depth + 5*find. "
        "valid counts pure rejection checks separately; original cognitive and condition totals remain in JSON and query metrics. "
        "fns is the raw count; fnscore groups exclusively owned helpers behind entry points, "
        "then adds a penalty for deeper delegation. Flat fan-outs earn the credit; forwarding chains do not. "
        "A reviewed security contract counts as one function, file and mechanism, not what it runs; "
        "a reviewed failure translation as one function and file (flowcheck contracts). "
        "shape: the densest stacking of execution mechanisms (loop, try, with, async "
        "with, ...); for a function its own, for a behaviour its worst function. "
        "Heuristics for comparing, not thresholds. --format json lists every function "
        "each behaviour runs and each function's structural profile."
    )


def display_files(result: dict) -> None:
    columns = (
        ("complexity", "cplx"),
        ("tokens", "tokens"),
        ("functions", "fns"),
        ("imports", "imp"),
        ("external", "ext"),
        ("consumers", "cons"),
        ("instability", "inst"),
        ("distance_max", "dist"),
        ("cross_domain", "xdom"),
        ("composition_distance", "comp"),
        ("errors", "err"),
        ("warnings", "warn"),
    )
    width = max(len(row["path"]) for row in result["files"])
    print(f"{'file':{width}}  " + " ".join(f"{label:>5}" for _, label in columns) + "  most complex")
    for row in result["files"]:
        values = " ".join(f"{'-' if row[key] is None else row[key]:>5}" for key, _ in columns)
        hardest = row["most_complex"]
        detail = f"{hardest['function']} ({hardest['complexity']})" if hardest and hardest["complexity"] else ""
        print(f"{row['path']:{width}}  {values}  {detail}")
    print(
        f"\nSorted by {result['sort']}. cplx: cognitive complexity; imp/cons: app files "
        "it imports / that import it; ext: external packages; inst: imp/(imp+cons); "
        "dist: furthest import; xdom: cross-domain imports; comp: distance from the app "
        "factory. --format json for everything."
    )


def display_locality(result: dict) -> None:
    metrics = result["metrics"]
    count = metrics["internal_imports"] or 1
    print(
        f"{metrics['internal_imports']} imports; distance total "
        f"{metrics['import_distance_total']}, mean "
        f"{metrics['import_distance_total'] / count:.2f}, max "
        f"{metrics['import_distance_max']}; {metrics['cross_domain_imports']} cross-domain"
    )
    print("\nBy domain (imports made):")
    for name, stats in result["domains"].items():
        mean = stats["distance_total"] / stats["imports"]
        print(f"  {name:28} {stats['imports']:3} imports  mean {mean:4.2f}  max {stats['distance_max']}  cross-domain {stats['cross_domain']}")
    print("\nFurthest imports:")
    for item in result["imports"][:10]:
        print(f"  {item['distance']}  {item['importer']} -> {item['imported']}")
    print("\nComposition distance (import chain from the app factory):")
    for path, entry in list(result["composition"].items())[:10]:
        print(f"  {entry['distance']:2}  {path}")
        print(f"      {' -> '.join(entry['chain'])}")


def display_timings(result: dict) -> None:
    measured = result["timings"]
    print(f"\nTimings: {measured['total_seconds']:.3f}s wall time (inclusive; nested and concurrent measurements overlap)")
    for category, title in (("stage", "Stages"), ("check", "Checks")):
        print(f"{title}, slowest first:")
        print(f"{'Total (s)':>10} {'Calls':>7} {'Max (s)':>10}  Snapshot / name")
        for item in measured["measurements"]:
            if item["category"] == category:
                print(f"{item['total_seconds']:10.4f} {item['calls']:7d} {item['max_seconds']:10.4f}  {item['snapshot']} / {item['name']}")


def display(result: dict) -> None:
    _display(result)
    if "timings" in result:
        display_timings(result)


def _display(result: dict) -> None:
    if model := result.get("repository_model"):
        state = "restored" if model["report_reused"] else "rebuilt" if model["rebuilt"] else "updated"
        print(f"Repository model {state}: {model['tracked_files']} tracked files, {model['changed_files']} changed, {model['deleted_files']} deleted")
        if model["report_reused"]:
            print("Previous findings restored; no rules or providers rerun")
        else:
            print(f"Rules evaluated: {model['rules_evaluated']}; cached rule results reused: {model['results_reused']}")
    if result["command"] == "rules":
        for line in (*TABLE_HEADER, *registry.documentation_table()):
            print(line)
        print()
        for line in (*TABLE_HEADER, *registry.documentation_table(provider=True)):
            print(line)
        return
    if result["command"] == "locality":
        display_locality(result)
        return
    if result["command"] == "files":
        display_files(result)
        return
    if result["command"] == "flow":
        display_flow(result)
        return
    if result["command"] == "dimensions":
        display_dimensions(result)
        return
    if result["command"] == "complexity":
        display_complexity(result)
        return
    if result["command"] == "hotspots":
        display_hotspots(result)
        return
    if result["command"] == "architecture":
        for rule in result["rules"]:
            print(f"{rule['rule']} ({rule['severity']})")
            for item in rule["constraints"]:
                groups = f" in {len(item['groups'])} groups" if item["groups"] else ""
                matched = f"{item['files']} files{groups}" if item["files"] else "matches nothing yet"
                print(f"  {', '.join(item['target'])}: {matched}")
                print(f"    {', '.join(item['primitives'])}")
        return
    if result["command"] == "visualize":
        print(f"Wrote {result['output']} ({result['findings']} findings)")
        return
    if result["command"] == "graph":
        for entry in result["entries"]:
            print(f"{entry['phase']}: {entry['symbol']} [{entry['lifetime']}] {entry['path']}")
        print(f"{result['call_edges']} call edges; {len(result['unresolved'])} unresolved sites")
        return
    if result["command"] == "contracts":
        for row in result["contracts"]:
            print(f"{row['status']:>8}  {row['symbol']}" + (" (failure translation)" if row["kind"] == "translation" else ""))
            if row["status"] == "changed":
                print(f'          "{row["symbol"]}": "{row["current"]}",')
        unreviewed = {row["kind"] for row in result["contracts"] if row["status"] != "reviewed"}
        if "security" in unreviewed:
            print(
                "Security guarantees are withheld for changed contracts. After reviewing "
                f"the new implementation, update SECURITY_CONTRACTS in {CONTRACTS_FILE}."
            )
        if "translation" in unreviewed:
            print(
                "A changed failure translation counts in full in every behaviour that reaches it. "
                f"After reviewing it, update TRANSLATION_CONTRACTS in {CONTRACTS_FILE}."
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
                f"[{status}; {finding['confidence']}; {finding['root_cause'] or category_of(finding['rule'])}] "
                f"{finding['message']}"
            )
            for evidence in finding["evidence"]:
                print(f"  Evidence: {evidence}")
            print(f"  Action: {finding['suggestion']}")
    summary = [f"{len(findings)} {status}" for status, findings in groups.items()]
    if result.get("suppressed"):
        summary.append(f"{result['suppressed']} suppressed")
    print("; ".join(summary))
    for name, value in result.get("metrics", {}).items():
        if isinstance(value, dict):
            print(f"{name}: {value['before']} -> {value['after']} ({value['change']:+d})")
        else:
            print(f"{name}: {value}")
    semantic = result.get("semantic_analysis", {})
    current = semantic.get("after", semantic)
    if current and not current["complete"]:
        print(f"Semantic coverage: {len(current['unresolved'])} unresolved sites; inspect with flowcheck graph --format json")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["query"]:
        from flowcheck import query  # noqa: PLC0415 - its own command line

        return query.main(argv[1:])
    parser = argparse.ArgumentParser(
        description="Architecture-aware static analysis for FlowForm",
        epilog="Questions about the code (where things are, how they connect): flowcheck query -h",
    )
    parser.add_argument(
        "command",
        choices=[
            "check",
            "suggest",
            "diff",
            "graph",
            "contracts",
            "rules",
            "visualize",
            "locality",
            "architecture",
            "files",
            "flow",
            "complexity",
            "dimensions",
            "hotspots",
        ],
    )
    parser.add_argument("location", nargs="?", help="flow: FILE:LINE whose values to explain; dimensions: FILE or FILE:LINE")
    parser.add_argument("--staged", action="store_true", help="diff: compare the Git index only, excluding unstaged edits")
    parser.add_argument("--base", default="HEAD", help="Compare against this commit (diff only)")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="FlowForm repository root")
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument(
        "--category",
        default="",
        choices=["", *sorted(set(registry.CATEGORIES.values()))],
        help="suggest: only this category (modernisation, complexity, ...)",
    )
    parser.add_argument("--confidence", default="", choices=["", *CONFIDENCE], help="suggest: the least confidence to show (high shows only high)")
    parser.add_argument("--suggestions", action="store_true", help="diff: compare suggestions instead of findings")
    parser.add_argument("--timings", action="store_true", help="Include wall-clock timings for stages and individual checks, slowest first")
    parser.add_argument("--full", action="store_true", help="check: rebuild the persistent repository model and evaluate every rule")
    parser.add_argument(
        "--sort",
        choices=files.NUMERIC,
        default="complexity",
        help="files: the metric to sort by (highest first)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("flowcheck-graph.html"),
        help="Where visualize writes the interactive diagram",
    )
    parser.add_argument(
        "--providers",
        default=",".join(providers.PROVIDERS),
        help=f"Allowlisted provider diagnostics: {','.join(providers.PROVIDERS)} or a subset (none for flowcheck rules only)",
    )
    arguments = parser.parse_args(argv)
    if arguments.staged and arguments.command != "diff":
        parser.error("--staged is only supported by diff")
    if arguments.full and arguments.command != "check":
        parser.error("--full is only supported by check")
    selected = list(dict.fromkeys(arguments.providers.split(",")))
    if selected == ["none"]:
        selected = []
    if unknown := set(selected) - set(providers.PROVIDERS):
        parser.error(f"unknown providers {sorted(unknown)}; choose from {list(providers.PROVIDERS)} or none")
    try:
        result, exit_code = report(
            analysis_root(arguments.root),
            arguments.command,
            arguments.base,
            selected,
            arguments.output,
            arguments.sort,
            arguments.location,
            timings=arguments.timings,
            category=arguments.category,
            confidence=arguments.confidence,
            suggestions=arguments.suggestions,
            staged=arguments.staged,
            incremental_check=arguments.command == "check",
            full=arguments.full,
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
