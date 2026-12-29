"""The analysis engine: visit each subject once, dispatch to subscribed checks.

Order of visits: modules, imports, functions (each followed by its calls),
mounted handlers, then semantic events grouped by kind, source line and
target. A rule's checks only see subjects in files its ``paths`` select. The
engine turns every ``Hit`` into a ``Diagnostic`` using the rule's declared
metadata, then applies declared rule interactions:

* ``supersedes``: a rule's finding removes findings of the superseded rules
  reported at the same path and line.
* ``fallback``: where a primary check reports the same finding (same
  location, symbol, rule, source expression and severity) as a fallback
  check, the primary report replaces it.
"""

from collections import defaultdict

from flowcheck import architecture as a
from flowcheck import registry, timing
from flowcheck.facts import Context as Context
from flowcheck.model import Diagnostic, ordered
from flowcheck.registry import Check, Hit
from flowcheck.semantic.model import EventKind
from flowcheck.sites import (
    CallSite,
    FunctionSite,
    Handler,
    ImportSite,
    ModuleSite,
    ProjectSite,
    import_sites,
)


def handlers(project, graph):
    for entry in graph.entries:
        if entry.phase != "handler":
            continue
        function = project.functions.get(entry.symbol)
        if function is not None:
            yield Handler(entry, function)


def event_groups(graph):
    groups = defaultdict(list)
    for event in graph.events:
        groups[(event.kind, event.source.path, event.source.line, event.target)].append(event)
    return sorted(groups.items(), key=lambda item: item[0])


def located(project, item) -> str:
    """The repository-relative file a subject is in."""
    if isinstance(item, list):  # a group of semantic events
        return item[0].source.path if item else ""
    if isinstance(item, ModuleSite):
        return item.path
    if isinstance(item, ProjectSite):
        return ""
    if isinstance(item, Handler):
        return project.paths.get(item.function.root().name, "")
    return project.paths.get(getattr(item, "module", ""), "")


def diagnostic(project, check: Check, hit: Hit) -> Diagnostic:
    rule = check.rule
    node = hit.node
    severity = hit.severity or rule.severity
    if hit.location is not None:
        path, line, symbol = hit.location.path, hit.location.line, hit.location.symbol
    else:
        module = node.root().name
        scope = node.scope()
        name = hit.symbol or (scope.qname() if hasattr(scope, "qname") else getattr(scope, "name", ""))
        path = project.paths[module]
        line = node.lineno or 1
        symbol = name.removeprefix(module + ".")
    return Diagnostic(
        rule=rule.id,
        root_cause=rule.root_cause,
        path=path,
        line=line,
        column=(node.col_offset or 0) + 1,
        symbol=symbol,
        message=hit.message or rule.message,
        evidence=hit.evidence,
        severity=severity,
        confidence=hit.confidence or rule.confidence_for(severity),
        suggestion=hit.suggestion or rule.suggestion,
        anchor=node.as_string() if hit.anchor is None else hit.anchor,
    )


@timing.timed("rules.run")
def run(project, checks: list[Check] | None = None, paths: dict[str, set[str]] | None = None) -> list[tuple[Check, Diagnostic]]:
    with project.activate():
        return _run(project, checks, paths)


def _run(project, checks: list[Check] | None, paths=None) -> list[tuple[Check, Diagnostic]]:
    if checks is None:
        # Every rule runs, so some query types: warm the server up while the
        # semantic model is built. A selection starts it on its first query, if any.
        project.types.prepare()
    ctx = project.facts
    subscribed: dict[object, list[Check]] = defaultdict(list)
    for check in registry.checks() if checks is None else checks:
        subscribed[check.subject].append(check)
    reports: list[tuple[Check, Diagnostic]] = []
    in_scope: dict[tuple[str, str], bool] = {}

    def applies(check: Check, item) -> bool:
        """Whether the subject's file is within the rule's declared paths."""
        path = located(project, item)
        if paths is not None and check.rule.scope == "file" and path not in paths.get(check.rule.id, set()):
            return False
        patterns = check.rule.paths
        if not patterns:
            return True
        key = (check.rule.id, path)
        if key not in in_scope:
            in_scope[key] = bool(path) and a.matches(path, patterns)
        return in_scope[key]

    def dispatch(subject, *arguments):
        for check in subscribed.get(subject, ()):
            if not applies(check, arguments[0]):
                continue
            name = f"{check.rule.id} {check.function.__module__}.{check.function.__qualname__}"
            with timing.measure(name, "check"):
                for hit in check.function(*arguments, ctx) or ():
                    reports.append((check, diagnostic(project, check, hit)))

    if ProjectSite in subscribed:
        dispatch(ProjectSite, ProjectSite(project))
    if ModuleSite in subscribed:
        for module in sorted(project.modules):
            dispatch(
                ModuleSite,
                ModuleSite(module, project.paths[module], project.modules[module]),
            )
    if ImportSite in subscribed:
        for site in import_sites(project):
            dispatch(ImportSite, site)
    if FunctionSite in subscribed or CallSite in subscribed:
        for name, function in project.functions.items():
            site = FunctionSite(name, function, function.root().name)
            dispatch(FunctionSite, site)
            if CallSite in subscribed:
                for call in project.calls[name]:
                    dispatch(CallSite, CallSite(call, site, project.resolve(call.func)))
    if Handler in subscribed:
        for handler in handlers(project, ctx.execution):
            dispatch(Handler, handler)
    if any(isinstance(subject, EventKind) for subject in subscribed):
        for (kind, *_), events in event_groups(ctx.execution):
            dispatch(kind, events)
    return reports


@timing.timed("rules.resolve")
def resolve(reports: list[tuple[Check, Diagnostic]]) -> list[Diagnostic]:
    """Apply declared rule interactions, remove duplicates and order findings."""
    rules = registry.rules()
    superseded: dict[str, set[tuple[str, int]]] = defaultdict(set)
    for check, finding in reports:
        for other in rules[finding.rule].supersedes:
            superseded[other].add((finding.path, finding.line))
    kept: dict[tuple, tuple[bool, Diagnostic]] = {}
    for check, finding in reports:
        if (finding.path, finding.line) in superseded.get(finding.rule, ()):
            continue
        key = (finding.line, finding.column, *finding.identity())
        primary = not check.fallback
        if key in kept and kept[key][0] and not primary:
            continue
        kept[key] = (primary, finding)
    return ordered([finding for _, finding in kept.values()])


def checks_for(rule_ids) -> list[Check]:
    """The checks of these rules, and of any rule that supersedes one of them:
    a superseding finding removes theirs, so it must run alongside."""
    wanted = set(rule_ids)
    wanted |= {rule.id for rule in registry.rules().values() if wanted & set(rule.supersedes)}
    return [check for check in registry.checks() if check.rule.id in wanted]


def analyse(project, rule_ids=None) -> list[Diagnostic]:
    """Flowcheck's findings for the project, before policy is applied: from
    every rule, or only from ``rule_ids``. Shared analyses (the semantic model,
    hotspot tables, solvers) are computed only when a running check needs them."""
    model = getattr(project, "repository_model", None)
    if model is None:
        return resolve(run(project, None if rule_ids is None else checks_for(rule_ids)))
    checks = registry.checks() if rule_ids is None else checks_for(rule_ids)
    wanted = {check.rule.id: check.rule for check in checks}
    cached = []
    work = {}
    for rule in wanted.values():
        owners = project.paths.values() if rule.scope == "file" else ("",)
        for owner in owners:
            reports = model.reports(rule, owner)
            if reports is None:
                work.setdefault(rule.id, set()).add(owner)
            else:
                cached.extend((rule.checks[index], finding) for index, finding in reports)
                model.reused += 1
    fresh = run(project, [check for check in checks if check.rule.id in work], work) if work else []
    for id, owners in work.items():
        rule = wanted[id]
        model.evaluated += 1
        for owner in owners:
            reports = [(check, finding) for check, finding in fresh if check.rule.id == id and (not owner or finding.path == owner)]
            model.save_reports(rule, owner, reports)
            model.units_evaluated += 1
    return resolve([*cached, *fresh])
