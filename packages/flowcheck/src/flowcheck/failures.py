"""The request-failure pipeline: every callback Litestar runs for one raised exception.

When a handler raises, Litestar runs, for the same exception:

    handler       the nearest match in ``exception_handlers`` (app, router or
                  controller): called as ``handler(request, exc)``
    problem map   the nearest match in a problem-details plugin's
                  ``exception_to_problem_detail_map``: ``convert(exc)``
    logging hook  ``LoggingConfig(exception_logging_handler=...)``: called as
                  ``hook(logger, scope, traceback)``, so the exception is only
                  reachable through ``sys.exception()``

FlowCheck finds the registrations in the flow graph (through builder methods
and dictionaries), and the points in each participant that hold the in-flight
exception: the exception parameter, and calls that read the active exception
from the interpreter. Rules can then ask whether two participants derive the
same thing from it, or re-decide what the framework already dispatched on.
"""

from dataclasses import dataclass
from functools import cached_property

from astroid import nodes

from flowcheck.flows import Flows, Point

# (registering callable, keyword) -> mechanism
SLOTS = {
    ("litestar.Litestar", "exception_handlers"): "handler",
    ("litestar.Router", "exception_handlers"): "handler",
    ("litestar.Controller", "exception_handlers"): "handler",
    (
        "litestar.plugins.problem_details.ProblemDetailsConfig",
        "exception_to_problem_detail_map",
    ): "problem map",
    (
        "litestar.logging.config.LoggingConfig",
        "exception_logging_handler",
    ): "logging hook",
}
# Position of the exception among each mechanism's parameters (None: not passed).
EXCEPTION_PARAMETER = {"handler": 1, "problem map": 0, "logging hook": None}
# Calls that read the exception currently being handled from interpreter state.
ACTIVE_EXCEPTION = frozenset({"sys.exception", "sys.exc_info"})
# Exceptions Litestar routes itself (to their own status), whatever is registered.
FRAMEWORK_DISPATCHED = frozenset({"litestar.exceptions.HTTPException"})


@dataclass(frozen=True)
class Participant:
    function: str
    mechanism: str
    registration: Point  # the argument that registers it
    exception: tuple[Point, ...]  # points in the function holding the exception


class Pipeline:
    def __init__(self, project, flows: Flows):
        self.project = project
        self.flows = flows

    @cached_property
    def registrations(self) -> list[tuple[str, Point]]:
        found = []
        for tree in self.project.modules.values():
            for call in tree.nodes_of_class(nodes.Call):
                target = self.project.resolve(call.func)
                for (callee, keyword), mechanism in SLOTS.items():
                    if target == callee:
                        point = self.flows.argument(call, keyword)
                        if point:
                            found.append((mechanism, point))
        return sorted(found)

    @cached_property
    def participants(self) -> list[Participant]:
        found = []
        for mechanism, registration in self.registrations:
            for function in sorted(self.flows.functions_in(registration)):
                found.append(
                    Participant(
                        function,
                        mechanism,
                        registration,
                        self.exception_points(function, mechanism),
                    )
                )
        return found

    def exception_points(self, function: str, mechanism: str) -> tuple[Point, ...]:
        node = self.project.functions[function]
        names = [arg.name for arg in [*node.args.posonlyargs, *(node.args.args or [])]]
        if names and isinstance(node.parent, nodes.ClassDef):
            names = names[1:]
        points = []
        index = EXCEPTION_PARAMETER[mechanism]
        if index is not None and index < len(names):
            parameter = self.flows.parameter(function, names[index])
            if parameter:
                points.append(parameter)
        points.extend(
            point
            for point in self.flows.within(function, "call")
            if point.name in ACTIVE_EXCEPTION
        )
        return tuple(points)

    @cached_property
    def dispatched(self) -> frozenset[str]:
        """Exception types the framework already routes on: the registered
        keys, and the exceptions Litestar handles itself."""
        keys = {
            point.symbol
            for _, registration in self.registrations
            for point in self.flows.origins(registration, control=False)
            if point.kind == "symbol" and self.is_exception(point.symbol)
        }
        return frozenset(keys | FRAMEWORK_DISPATCHED)

    def is_exception(self, qualified: str) -> bool:
        if qualified in self.project.classes:
            return any(
                ancestor in {"Exception", "BaseException", "builtins.Exception"}
                or ancestor.endswith(("Error", "Exception"))
                for ancestor in self.project.ancestors(qualified) - {qualified}
            ) or qualified.endswith(("Error", "Exception"))
        return qualified.endswith(("Error", "Exception"))

    def repeated(self) -> list[tuple[str, list[tuple[Participant, Point]]]]:
        """App functions applied to the in-flight exception by more than one
        participant: the same classification derived twice for one failure."""
        uses: dict[str, list[tuple[Participant, Point]]] = {}
        for participant in self.participants:
            seen: set[Point] = set()
            for source in participant.exception:
                for point in self.flows.affects(source, control=False):
                    if self.flows.runs_app_function(point) and point not in seen:
                        seen.add(point)
                        uses.setdefault(point.name, []).append((participant, point))
        return [
            (callee, sorted(found, key=lambda item: (item[1].path, item[1].line)))
            for callee, found in sorted(uses.items())
            if len({participant.function for participant, _ in found}) > 1
        ]

    def redecisions(self, participant: Participant) -> list[tuple[Point, str]]:
        """Conditions in a participant that test the exception against a type
        the framework already dispatches on, named in the condition itself."""
        found = []
        for guard in self.flows.within(participant.function, "guard"):
            origins = self.flows.origins(guard, control=False)
            if not origins & set(participant.exception):
                continue
            test = self.flows.nodes.get(guard)
            named = {
                self.project.resolve(item)
                for item in (
                    test.nodes_of_class((nodes.Name, nodes.Attribute)) if test else ()
                )
            }
            for symbol in sorted(named & self.dispatched):
                found.append((guard, symbol))
                break
        return found
