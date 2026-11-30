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
from functools import cached_property

from flowcheck import architecture as a
from flowcheck import contribution, registry, timing
from flowcheck.architecture import Architecture
from flowcheck.effects import Effects
from flowcheck.graphs import Graphs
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


class Context:
    """Shared, lazily computed facts available to every check."""

    def __init__(self, project):
        self.project = project
        self.arch = Architecture(project)
        self._memo: dict = {}

    @cached_property
    def execution(self):
        return self.project.execution()

    @cached_property
    @timing.timed("shared.contributions")
    def contributions(self):
        """What each function adds: forwards, constant, ... (see contribution.py)."""
        return contribution.classify(self.project)

    @cached_property
    @timing.timed("shared.effects")
    def effects(self):
        """Which functions are provably free of side effects (see effects.py)."""
        return Effects(self.project)

    @cached_property
    @timing.timed("shared.graphs")
    def graph(self):
        """Call, reachability and import graphs (see graphs.py)."""
        return Graphs(self.project, self.execution)

    @property
    def types(self):
        """Inferred types from the project's type server (see typeserver.py)."""
        return self.project.types

    def memo(self, key, factory):
        """Cache a derived fact for this analysis (e.g. per function)."""
        if key not in self._memo:
            name = key[0] if isinstance(key, tuple) else key
            with timing.measure(f"shared.{name}"):
                self._memo[key] = factory()
        return self._memo[key]

    @cached_property
    def call_edges(self) -> dict[tuple[str, int], list]:
        """Execution call/await edges by (path, line)."""
        edges = defaultdict(list)
        for edge in self.execution.edges:
            if edge.kind in {"call", "await"}:
                edges[(edge.source.path, edge.source.line)].append(edge)
        return edges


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
        confidence=rule.confidence_for(severity),
        suggestion=hit.suggestion or rule.suggestion,
        anchor=node.as_string() if hit.anchor is None else hit.anchor,
    )


@timing.timed("rules.run")
def run(project, checks: list[Check] | None = None) -> list[tuple[Check, Diagnostic]]:
    project.types.prepare()  # warms up while the semantic model is built
    ctx = Context(project)
    subscribed: dict[object, list[Check]] = defaultdict(list)
    for check in registry.checks() if checks is None else checks:
        subscribed[check.subject].append(check)
    reports: list[tuple[Check, Diagnostic]] = []
    in_scope: dict[tuple[str, str], bool] = {}

    def applies(check: Check, item) -> bool:
        """Whether the subject's file is within the rule's declared paths."""
        patterns = check.rule.paths
        if not patterns:
            return True
        path = located(project, item)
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


def analyse(project) -> list[Diagnostic]:
    """Every flowcheck finding for the project, before policy is applied."""
    return resolve(run(project))
