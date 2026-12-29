"""Derived facts owned by one immutable project snapshot, shared by rules and reports."""

from collections import defaultdict
from collections.abc import Callable
from functools import cached_property

from complexipy import code_complexity

from flowcheck import contribution, decisions, egraph, hotspots, structure, timing
from flowcheck.architecture import Architecture
from flowcheck.cfg import CFG, build
from flowcheck.effects import Effects
from flowcheck.failure_model import Model
from flowcheck.failures import Pipeline
from flowcheck.graphs import Graphs
from flowcheck.operations import Operations
from flowcheck.system import System


class Context:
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
        return contribution.classify(self.project)

    @cached_property
    @timing.timed("shared.effects")
    def effects(self):
        return Effects(self.project)

    @cached_property
    @timing.timed("shared.graphs")
    def graph(self):
        return Graphs(self.project, self.execution)

    @property
    def types(self):
        return self.project.types

    def memo(self, key, factory):
        if key not in self._memo:
            name = key[0] if isinstance(key, tuple) else key
            with timing.measure(f"shared.{name}"):
                self._memo[key] = factory()
        return self._memo[key]

    def shape(self, function):
        return self.memo(("shape", function.qname()), lambda: structure.profile(function))

    def decisions(self, function):
        return self.memo(("decisions", function.qname()), lambda: decisions.profile(function))

    def region(self, function):
        return self.memo(("region", function.qname()), lambda: structure.region(function))

    def saturated(self, function, pure: Callable[[str], bool] | None = None):
        predicate = self.effects.is_pure if pure is None else pure
        return self.memo(("egraph", function.qname(), predicate), lambda: egraph.analyse(self.project, function, predicate))

    def complexity(self, module):
        return self.memo(("complexity", module), lambda: code_complexity(self.project.sources[module]))

    @cached_property
    @timing.timed("shared.operations")
    def operations(self) -> Operations:
        """What every call site and meaningful statement does (operations.py)."""
        return Operations(self.project, self.effects)

    def cfg(self, function) -> CFG:
        """The function's control-flow graph (cfg.py)."""
        return self.memo(("cfg", function.qname()), lambda: build(function))

    @cached_property
    @timing.timed("shared.system")
    def system(self) -> System:
        """Endpoints, stores, identities and contracts (system.py, system.toml)."""
        return System(self.project)

    @cached_property
    def pipeline(self):
        return self.memo("failure-pipeline", lambda: Pipeline(self.project, self.graph.flows))

    @cached_property
    def failure_model(self):
        return self.memo(("failure-model", self.pipeline), lambda: Model(self.project, self.pipeline))

    @cached_property
    def hotspots(self):
        return self.memo("hotspots", lambda: hotspots.table(self.project, self.graph, self.effects))

    @cached_property
    def call_edges(self) -> dict[tuple[str, int], list]:
        edges = defaultdict(list)
        for edge in self.execution.edges:
            if edge.kind in {"call", "await"}:
                edges[(edge.source.path, edge.source.line)].append(edge)
        return edges
