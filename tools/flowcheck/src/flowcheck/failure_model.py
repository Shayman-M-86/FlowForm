"""How Litestar turns a raised exception into a response and log lines, as a
model the symbolic evaluator (symbolic.py) and Z3 can answer questions about.

Litestar's behaviour, as implemented in the installed version:

* ``exception_handlers`` maps exception classes or status codes to handlers.
  The problem-details plugin adds entries at startup, replacing equal keys:
  ``ProblemDetailsException``, ``HTTPException`` when
  ``enable_for_all_http_exceptions`` is set, and every key of
  ``exception_to_problem_detail_map`` (its converter's result is rendered).
* For a raised exception, an ``HTTPException`` first looks up its status code;
  any other exception falls back to a ``500`` entry. Otherwise the nearest
  class in the exception's MRO with an entry wins
  (``litestar.middleware._internal.exceptions.middleware.get_exception_handler``).
* With no handler, an ``HTTPException`` responds with its own status code and
  anything else with 500.
* ``LoggingConfig(log_exceptions="always", exception_logging_handler=hook)``
  calls ``hook(logger, scope, traceback)`` for every exception.

The exceptions modelled are the app's own, Litestar's HTTP exceptions (client
exceptions carry 4xx, server exceptions 5xx), and ``Other``: anything else.
"""

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

import astroid
import z3
from astroid import nodes

from flowcheck.failures import Participant, Pipeline
from flowcheck.symbolic import (
    HTTP_EXCEPTION,
    OPAQUE,
    OTHER,
    PROBLEM,
    Exc,
    ExceptionClass,
    Logger,
    Machine,
    Outcome,
    Trace,
    Unsupported,
)

LITESTAR_MODULES = (
    "litestar.exceptions.http_exceptions",
    "litestar.plugins.problem_details",
)
CLIENT = "litestar.exceptions.http_exceptions.ClientException"
SERVER = "litestar.exceptions.http_exceptions.InternalServerException"
PROBLEM_CONFIG = "litestar.plugins.problem_details.ProblemDetailsConfig"
BASE_EXCEPTION = "builtins.BaseException"
# Log levels that report a failure (debug and info do not).
FAILURE_LEVELS = frozenset({"warning", "warn", "error", "exception", "critical", "fatal"})


def universe(project) -> dict[str, ExceptionClass]:
    candidates = list(project.classes.values())
    for module in LITESTAR_MODULES:
        try:
            tree = astroid.MANAGER.ast_from_module_name(module)
        except astroid.AstroidBuildingError:
            continue
        candidates.extend(item for item in tree.body if isinstance(item, nodes.ClassDef))
    found = {}
    for cls in candidates:
        if cls.qname() in project.classes and project.hierarchy.non_exception(cls.qname()) is True:
            continue
        try:
            mro = tuple(item.qname() for item in cls.mro())
        except astroid.exceptions.MroError, astroid.exceptions.InferenceError:
            continue
        if BASE_EXCEPTION not in mro:
            continue
        low, high = (400, 499) if CLIENT in mro else (500, 599) if SERVER in mro else (400, 599)
        found[cls.qname()] = ExceptionClass(cls.qname(), mro, HTTP_EXCEPTION in mro, low, high)
    found[OTHER] = ExceptionClass(OTHER, (OTHER, "builtins.Exception", BASE_EXCEPTION, "builtins.object"), False)
    return found


def domain(cls: ExceptionClass, status) -> Any:
    return z3.And(status >= cls.low, status <= cls.high)


@dataclass(frozen=True)
class Route:
    """Where Litestar sends an exception."""

    mechanism: str  # "handler", "problem map", "problem details" (the plugin renders its status)
    function: str | None = None


@dataclass
class Analysis:
    """One failure callback, run for every exception that reaches it."""

    participant: Participant
    reached: list[ExceptionClass] = field(default_factory=list)
    outcomes: dict[str, list[Outcome]] = field(default_factory=dict)
    responses: dict[str, Any] = field(default_factory=dict)  # class -> status Litestar responds with
    trace: Trace = field(default_factory=Trace)
    unsupported: str = ""

    @property
    def complete(self) -> bool:
        return not self.unsupported


class Model:
    def __init__(self, project, pipeline: Pipeline):
        self.project = project
        self.pipeline = pipeline
        self.universe = universe(project)
        self.status = z3.Int("status_code")

    @cached_property
    def handlers(self) -> dict[Any, Route]:
        found: dict[Any, Route] = {}
        callbacks = {p.function: p.mechanism for p in self.pipeline.participants if p.mechanism in {"handler", "problem map"}}
        for mechanism in ("handler", "problem map"):  # the plugin's entries replace the app's
            for tree in self.project.modules.values():
                for table in tree.nodes_of_class(nodes.Dict):
                    for key, value in table.items:
                        function = self.project.resolve(value) if key is not None else ""
                        if callbacks.get(function) != mechanism:
                            continue
                        resolved = self.key(key)
                        if resolved is not None:
                            found[resolved] = Route(mechanism, function)
        if self.problem_details is not None:
            found[PROBLEM] = Route("problem details")
            if self.problem_details:
                found[HTTP_EXCEPTION] = Route("problem details")
        return found

    @cached_property
    def problem_details(self) -> bool | None:
        """None without the plugin; else whether it renders every HTTP exception."""
        enabled = None
        for tree in self.project.modules.values():
            for call in tree.nodes_of_class(nodes.Call):
                if self.project.resolve(call.func) != PROBLEM_CONFIG:
                    continue
                enabled = bool(enabled)
                for keyword in call.keywords or []:
                    if keyword.arg == "enable_for_all_http_exceptions":
                        if not isinstance(keyword.value, nodes.Const):
                            raise Unsupported("enable_for_all_http_exceptions is not a literal")
                        enabled = enabled or bool(keyword.value.value)
        return enabled

    @staticmethod
    def key(node):
        try:
            inferred = next(node.infer())
        except astroid.exceptions.InferenceError, StopIteration:
            return None
        if isinstance(inferred, nodes.ClassDef):
            return inferred.qname()
        if isinstance(inferred, nodes.Const) and isinstance(inferred.value, int):
            return inferred.value
        return None

    def route(self, cls: ExceptionClass) -> Route | None:
        handlers = self.handlers
        fallback = None
        if cls.http:
            if any(isinstance(key, int) for key in handlers):
                raise Unsupported("status-code handlers for a symbolic status")
        else:
            fallback = handlers.get(500)
        return next((handlers[name] for name in cls.ancestry if name in handlers), fallback)

    def response(self, cls: ExceptionClass) -> Any:
        """The status Litestar responds with (an int or a Z3 term)."""
        route = self.route(cls)
        if route is None or route.mechanism == "problem details":
            return self.status if cls.http else 500
        machine = Machine(self.project, self.universe)
        function = self.project.functions[route.function]
        exception = Exc(cls)
        arguments = [exception] if route.mechanism == "problem map" else [OPAQUE, exception]
        outcomes = [outcome for outcome in machine.run(function, arguments, exception) if outcome.kind == "return"]
        statuses = []
        for outcome in outcomes:
            value = outcome.value
            if not hasattr(value, "status"):
                raise Unsupported(f"{route.function} returns no response")
            statuses.append((outcome.cond, value.status))
        if not statuses:
            raise Unsupported(f"{route.function} never returns")
        return machine.merge(statuses)

    def reaches(self, participant: Participant, cls: ExceptionClass) -> bool:
        if participant.mechanism == "logging hook":
            return True
        route = self.route(cls)
        return route is not None and route.function == participant.function

    def analyse(self, participant: Participant) -> Analysis:
        analysis = Analysis(participant)
        function = self.project.functions[participant.function]
        machine = Machine(self.project, self.universe)
        analysis.trace = machine.trace
        try:
            for cls in self.universe.values():
                if not self.reaches(participant, cls):
                    continue
                exception = Exc(cls)
                arguments = {
                    "logging hook": [Logger(), OPAQUE, OPAQUE],
                    "handler": [OPAQUE, exception],
                    "problem map": [exception],
                }[participant.mechanism]
                analysis.reached.append(cls)
                analysis.responses[cls.qname] = self.response(cls)
                analysis.outcomes[cls.qname] = machine.run(function, arguments, exception)
        except Unsupported as reason:
            analysis.unsupported = str(reason) or type(reason).__name__
        return analysis

    @cached_property
    def analyses(self) -> list[Analysis]:
        return [self.analyse(participant) for participant in self.pipeline.participants]


@dataclass(frozen=True)
class Decision:
    """One place an exception's class is decided on while it is handled."""

    where: str  # "Litestar" or the app function deciding
    within: str  # the callback it runs in ("" for Litestar's own dispatch)
    node: Any = None


def decisions(model: Model, cls: ExceptionClass) -> list[Decision]:
    """Every decision on ``cls`` while one exception of it is handled:
    Litestar's handler lookup, then each callback's own class checks (a
    helper run by two callbacks decides twice)."""
    found = []
    if model.route(cls) is not None:
        found.append(Decision("Litestar", ""))
    for analysis in model.analyses:
        if not analysis.complete or cls not in analysis.reached:
            continue
        for function, places in analysis.trace.decisions.get(cls.qname, {}).items():
            found.append(Decision(function, analysis.participant.function, places[0]))
    return found


def setup(model: Model) -> list[str]:
    """What wires the failure pipeline up, besides the callbacks: the app
    functions that register them or build what is registered, and the
    class-keyed tables the callbacks read."""
    flows = model.pipeline.flows
    callbacks = {p.function for p in model.pipeline.participants}
    found = set()
    for _, registration in model.pipeline.registrations:
        if registration.symbol in model.project.functions:
            found.add(registration.symbol)
        for point in flows.origins(registration, control=False):
            if point.kind == "call" and flows.runs_app_function(point):
                found.add(point.name)
            if point.kind == "symbol" and point.symbol in model.project.functions:
                found.add(point.symbol)
    for analysis in model.analyses:
        for decided in analysis.trace.decisions.values():
            for node in (node for places in decided.values() for node in places):
                if isinstance(node, nodes.Subscript) and isinstance(node.value, nodes.Name):
                    _, definitions = node.value.lookup(node.value.name)
                    scope = definitions[0].scope() if len(definitions) == 1 else None
                    if isinstance(scope, nodes.Module):
                        found.add(f"{scope.name}.{node.value.name}")
    return sorted(found - callbacks)


def counterexample(cls: ExceptionClass, status, *conditions) -> str | None:
    """An exception (and status code, when it has one) satisfying the
    conditions, or None when Z3 proves there is none."""
    solver = z3.Solver()
    solver.add(domain(cls, status), *conditions)
    if solver.check() != z3.sat:
        return None
    if not cls.http:
        return cls.name if cls.qname != "Other" else "an exception of no modelled class"
    value = solver.model().eval(status, model_completion=True)
    return f"{cls.name}(status_code={value})"
