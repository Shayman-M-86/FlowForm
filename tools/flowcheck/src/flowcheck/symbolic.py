"""Symbolic execution of the small functions Litestar calls for a raised exception.

The exception's class is finite and known: every exception class in ``app/``,
Litestar's HTTP exceptions, and ``Other`` (any exception none of them match).
So the evaluator runs a function once per class, with ``isinstance``, ``__mro__``
and class-keyed tables decided concretely, and keeps the one value that is not
known statically, an HTTP exception's ``status_code``, as a Z3 integer. Branches
on it fork; Z3 decides which paths are feasible.

Supported: assignments (including tuple unpacking), ``if``/``elif``/``else``,
``return``, ``raise``, calls into app functions (inlined, a few levels deep),
``isinstance``, ``type(x).__mro__``, ``next(<generator>)``, tuple and table
subscripts, comparisons, boolean operators, conditional expressions, module
constants (resolved by Astroid), ``sys.exception()``, logger calls, and the
Litestar values a failure callback builds (``ProblemDetailsException``,
``.to_response()``, ``Response``). Anything else that a decision depends on
raises ``Unsupported``: the evaluator never guesses, it gives up, and the rules
built on it report nothing for that function.
"""

from dataclasses import dataclass, field
from typing import Any

import z3
from astroid import nodes
from astroid.exceptions import InferenceError
from astroid.util import UninferableBase

from flowcheck.structure import owner
from flowcheck.syntax import FUNCTION

PROBLEM = "litestar.plugins.problem_details.ProblemDetailsException"
RESPONSE = "litestar.response.base.Response"
HTTP_EXCEPTION = "litestar.exceptions.http_exceptions.HTTPException"
OTHER = "Other"  # an exception of none of the known classes
LOG_LEVELS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log"}
DEPTH = 4


class Unsupported(Exception):
    """The function does something the evaluator does not model."""


@dataclass(frozen=True)
class ExceptionClass:
    qname: str
    ancestry: tuple[str, ...]  # the MRO, as qualified names
    http: bool  # has a status_code (Litestar HTTPException family)
    low: int = 400  # the status codes it can carry
    high: int = 599

    @property
    def name(self) -> str:
        return self.qname.rsplit(".", 1)[-1]


@dataclass(frozen=True)
class Exc:
    cls: ExceptionClass


@dataclass(frozen=True)
class ClassRef:
    qname: str


@dataclass(frozen=True)
class TypeOf:
    cls: ExceptionClass


@dataclass(frozen=True)
class FuncRef:
    node: Any  # astroid FunctionDef


@dataclass(frozen=True)
class Builtin:
    name: str


@dataclass(frozen=True)
class Tuple:
    items: tuple


@dataclass(frozen=True)
class Table:
    """A dict literal; keys are classes, ints or strings."""

    entries: tuple  # ((key, value node), ...)
    owner: Any  # the Dict node, for evaluation scope


@dataclass(frozen=True)
class Problem:
    status: Any


@dataclass(frozen=True)
class Response:
    status: Any


@dataclass(frozen=True)
class Bound:
    receiver: Any
    name: str


@dataclass(frozen=True)
class Logger:
    pass


class _Opaque:
    def __repr__(self):
        return "<opaque>"


OPAQUE = _Opaque()


@dataclass
class State:
    env: dict
    cond: tuple = ()
    logs: tuple = ()


@dataclass(frozen=True)
class Outcome:
    kind: str  # "return", "raise" or "end"
    cond: Any  # z3 Bool
    value: Any
    logs: tuple  # ((level, node), ...)


@dataclass
class Trace:
    """What one run observed, for the rules."""

    branches: dict = field(default_factory=dict)  # (id(if), taken) -> [(class, cond)]
    compares: dict = field(default_factory=dict)  # id(compare) -> [(class, cond, value)]
    nodes: dict = field(default_factory=dict)  # id -> node
    # class -> {function: [nodes]}: where the exception's class is decided on
    # (isinstance, an MRO walk, a class-keyed table lookup)
    decisions: dict = field(default_factory=dict)


def conjunction(conds) -> Any:
    return z3.And(*conds) if conds else z3.BoolVal(True)


def feasible(*conds) -> bool:
    solver = z3.Solver()
    solver.add(*conds)
    return solver.check() == z3.sat


def is_symbolic(value) -> bool:
    return isinstance(value, (z3.ArithRef, z3.BoolRef))


def as_int(value) -> z3.ArithRef:
    """An integer value (a Python int or a Z3 integer term) as a Z3 term."""
    if isinstance(value, z3.ArithRef):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return z3.IntVal(value)
    raise Unsupported(f"not an integer: {value!r}")


def as_z3(value):
    if is_symbolic(value):
        return value
    if isinstance(value, bool):
        return z3.BoolVal(value)
    if isinstance(value, int):
        return z3.IntVal(value)
    raise Unsupported(f"not a number: {value!r}")


class Machine:
    def __init__(self, project, universe: dict[str, ExceptionClass]):
        self.project = project
        self.universe = universe
        self.status = z3.Int("status_code")
        self.exception: Exc | None = None
        self.trace = Trace()
        self.depth = 0

    def decide(self, node) -> None:
        """Record that the exception's class is decided on at ``node``."""
        cls = self.current()
        function = owner(node)
        if cls is not None and function is not None:
            found = self.trace.decisions.setdefault(cls.qname, {}).setdefault(function.qname(), [])
            if node not in found:
                found.append(node)

    def current(self) -> ExceptionClass | None:
        return self.exception.cls if self.exception else None

    def domain(self):
        """What is known about the symbolic status code."""
        cls = self.exception.cls if self.exception else None
        low, high = (cls.low, cls.high) if cls else (400, 599)
        return z3.And(self.status >= low, self.status <= high)

    # Running functions -----------------------------------------------------

    def run(self, function, arguments: list, exception: Exc | None) -> list[Outcome]:
        self.exception = exception
        return self.call(function, arguments, {}, (), ())

    def call(self, function, arguments: list, keywords: dict, cond: tuple, logs: tuple) -> list[Outcome]:
        if self.depth >= DEPTH:
            raise Unsupported("call depth")
        names = [arg.name for arg in [*function.args.posonlyargs, *(function.args.args or [])]]
        if isinstance(function.parent, nodes.ClassDef):
            raise Unsupported("method")
        if len(arguments) > len(names) or function.args.vararg or function.args.kwarg:
            raise Unsupported("arguments")
        env = dict(zip(names, arguments, strict=False))
        env.update(keywords)
        defaults = function.args.defaults or []
        for name, default in zip(names[len(names) - len(defaults) :], defaults, strict=True):
            env.setdefault(name, self.expr(default, State({})))
        if set(names) - set(env):
            raise Unsupported("missing argument")
        self.depth += 1
        try:
            outcomes: list[Outcome] = []
            for state in self.block(function.body, State(env, cond, logs), outcomes):
                outcomes.append(Outcome("end", conjunction(state.cond), None, state.logs))
            return outcomes
        finally:
            self.depth -= 1

    # Statements -------------------------------------------------------------

    def block(self, statements, state: State, outcomes: list) -> list[State]:
        states = [state]
        for statement in statements:
            following = []
            for current in states:
                following.extend(self.statement(statement, current, outcomes))
            states = following
            if not states:
                break
        return states

    def statement(self, statement, state: State, outcomes: list) -> list[State]:
        if isinstance(statement, nodes.Expr):
            if isinstance(statement.value, nodes.Const) and isinstance(statement.value.value, str):
                return [state]  # docstring
            self.expr(statement.value, state)
            return [state]
        if isinstance(statement, nodes.Pass):
            return [state]
        if isinstance(statement, (nodes.Assign, nodes.AnnAssign)):
            if statement.value is None:
                return [state]
            value = self.expr(statement.value, state)
            targets = statement.targets if isinstance(statement, nodes.Assign) else [statement.target]
            for target in targets:
                self.bind(target, value, state)
            return [state]
        if isinstance(statement, nodes.Return):
            value = self.expr(statement.value, state) if statement.value else None
            outcomes.append(Outcome("return", conjunction(state.cond), value, state.logs))
            return []
        if isinstance(statement, nodes.Raise):
            value = self.expr(statement.exc, state) if statement.exc else None
            outcomes.append(Outcome("raise", conjunction(state.cond), value, state.logs))
            return []
        if isinstance(statement, nodes.If):
            return self.branch(statement, state, outcomes)
        if isinstance(statement, (*FUNCTION, nodes.ClassDef)):
            return [state]
        raise Unsupported(type(statement).__name__)

    def bind(self, target, value, state: State) -> None:
        if isinstance(target, nodes.AssignName):
            state.env[target.name] = value
        elif isinstance(target, nodes.Tuple):
            if not isinstance(value, Tuple) or len(value.items) != len(target.elts):
                raise Unsupported("unpacking")
            for item, element in zip(target.elts, value.items, strict=True):
                self.bind(item, element, state)
        # Attribute and subscript stores do not change what the evaluator tracks.

    def branch(self, statement, state: State, outcomes: list) -> list[State]:
        test = self.truth(self.expr(statement.test, state))
        self.trace.nodes[id(statement)] = statement
        results = []
        for taken, block in ((True, statement.body), (False, statement.orelse)):
            if isinstance(test, bool):
                if test != taken:
                    continue
                cond = state.cond
            else:
                cond = (*state.cond, test if taken else z3.Not(test))
                if not feasible(self.domain(), *cond):
                    continue
            self.trace.branches.setdefault((id(statement), taken), []).append((self.current(), conjunction(cond)))
            forked = State(dict(state.env), cond, state.logs)
            results.extend(self.block(block, forked, outcomes))
        return results

    # Expressions ------------------------------------------------------------

    def truth(self, value):
        if isinstance(value, z3.BoolRef):
            return value
        if isinstance(value, z3.ArithRef):
            return value != 0
        if value is OPAQUE:
            raise Unsupported("condition on an unmodelled value")
        if isinstance(value, (bool, int, str)) or value is None:
            return bool(value)
        if isinstance(value, Tuple):
            return bool(value.items)
        return True

    def expr(self, node, state: State):
        method = getattr(self, f"expr_{type(node).__name__}", None)
        return method(node, state) if method else OPAQUE

    def expr_Const(self, node, state):
        return node.value

    def expr_Tuple(self, node, state):
        return Tuple(tuple(self.expr(item, state) for item in node.elts))

    def expr_Dict(self, node, state):
        entries = []
        for key, value in node.items:
            if key is None:
                return OPAQUE  # ** unpacking
            entries.append((self.expr(key, state), value))
        return Table(tuple(entries), node)

    def expr_Name(self, node, state):
        if node.name in state.env:
            return state.env[node.name]
        if node.name in {"isinstance", "type", "next", "issubclass"}:
            return Builtin(node.name)
        return self.infer(node)

    def infer(self, node):
        try:
            inferred = list(node.infer())
        except InferenceError:
            return OPAQUE
        if len(inferred) != 1 or isinstance(inferred[0], UninferableBase):
            return OPAQUE
        value = inferred[0]
        if isinstance(value, nodes.ClassDef):
            return ClassRef(value.qname())
        if isinstance(value, FUNCTION):
            return FuncRef(value)
        if isinstance(value, nodes.Const):
            return value.value
        if isinstance(value, nodes.Module):
            return Builtin(f"module:{value.name}")
        if isinstance(value, nodes.Dict):
            return self.expr_Dict(value, State({}))
        if isinstance(value, nodes.Tuple):
            return self.expr_Tuple(value, State({}))
        return OPAQUE

    def expr_Attribute(self, node, state):
        base = self.expr(node.expr, state)
        name = node.attrname
        if isinstance(base, Exc):
            if name == "status_code":
                return self.status if base.cls.http else OPAQUE
            return OPAQUE
        if isinstance(base, TypeOf) and name == "__mro__":
            self.decide(node)
            return Tuple(tuple(ClassRef(qname) for qname in base.cls.ancestry))
        if base == Builtin("module:sys") and name in {"exception", "exc_info"}:
            return Builtin(f"sys.{name}")
        if isinstance(base, Logger) and name in LOG_LEVELS:
            return Bound(base, name)
        if isinstance(base, Problem) and name == "to_response":
            return Bound(base, name)
        if isinstance(base, (Problem, Response)) and name == "status_code":
            return base.status
        if base is OPAQUE or isinstance(base, Builtin):
            return self.infer(node) if base is not OPAQUE else OPAQUE
        return OPAQUE

    def expr_Subscript(self, node, state):
        base = self.expr(node.value, state)
        key = self.expr(node.slice, state)
        if isinstance(base, Tuple) and isinstance(key, int) and -len(base.items) <= key < len(base.items):
            return base.items[key]
        if isinstance(base, Table):
            if isinstance(key, ClassRef):
                self.decide(node)
            for candidate, value in base.entries:
                if candidate == key:
                    return self.expr(value, State({}))
            if isinstance(key, ClassRef):
                raise Unsupported("missing table key")
        return OPAQUE

    def expr_Compare(self, node, state):
        left = self.expr(node.left, state)
        result: Any = True
        for operator, right_node in node.ops:
            right = self.expr(right_node, state)
            self.record(node, node.left, left, right, state)
            part = self.compare(operator, left, right)
            if part is OPAQUE:
                return OPAQUE
            result = part if result is True else self.both(result, part)
            left = right
        return result

    def record(self, node, left_node, left, right, state):
        """Comparisons of a local value against an HTTP status constant: the
        status a callback decided on."""
        if isinstance(left_node, nodes.Name) and isinstance(right, int) and 100 <= right <= 599 and not isinstance(right, bool):
            if isinstance(left, int) or isinstance(left, z3.ArithRef):
                self.trace.nodes[id(node)] = node
                self.trace.compares.setdefault(id(node), []).append((self.current(), conjunction(state.cond), left))

    def both(self, a, b):
        if isinstance(a, bool) and isinstance(b, bool):
            return a and b
        return z3.And(as_z3(a), as_z3(b))

    def compare(self, operator, left, right):
        if operator in {"in", "not in"}:
            if isinstance(right, Table):
                found = any(key == left for key, _ in right.entries)
            elif isinstance(right, Tuple):
                found = left in right.items
            else:
                return OPAQUE
            return found if operator == "in" else not found
        if operator in {"is", "is not"}:
            if left is OPAQUE or right is OPAQUE or is_symbolic(left) or is_symbolic(right):
                return OPAQUE
            same = left == right if left is None or right is None else left is right or left == right
            return same if operator == "is" else not same
        numeric = all(isinstance(value, (int, z3.ArithRef)) and not isinstance(value, bool) for value in (left, right))
        if not numeric:
            if operator in {"==", "!="} and not any(value is OPAQUE or is_symbolic(value) for value in (left, right)):
                return (left == right) == (operator == "==")
            return OPAQUE
        if isinstance(left, int) and isinstance(right, int):
            return {
                "<": left < right,
                "<=": left <= right,
                ">": left > right,
                ">=": left >= right,
                "==": left == right,
                "!=": left != right,
            }[operator]
        a, b = as_int(left), as_int(right)
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b, "!=": a != b}[operator]

    def expr_BoolOp(self, node, state):
        """Short-circuits like Python: ``isinstance(e, HTTPException) and
        e.status_code < 500`` never reads the status of another exception."""
        decisive = node.op == "or"  # the value that stops evaluation
        symbolic = []
        for item in node.values:
            raw = self.expr(item, state)
            if raw is OPAQUE:
                return OPAQUE  # unknown, which only matters if a decision depends on it
            value = self.truth(raw)
            if isinstance(value, bool):
                if value == decisive:
                    return decisive  # And(..., False) is False, Or(..., True) is True
                continue
            symbolic.append(value)
        if not symbolic:
            return not decisive
        return self.join(node.op, symbolic)

    @staticmethod
    def join(operator, values):
        return z3.And(*values) if operator == "and" else z3.Or(*values)

    def expr_UnaryOp(self, node, state):
        value = self.expr(node.operand, state)
        if node.op == "not":
            value = self.truth(value)
            return (not value) if isinstance(value, bool) else z3.Not(value)
        if node.op == "-" and isinstance(value, (int, z3.ArithRef)):
            return -value
        return OPAQUE

    def expr_IfExp(self, node, state):
        test = self.truth(self.expr(node.test, state))
        body, orelse = self.expr(node.body, state), self.expr(node.orelse, state)
        if isinstance(test, bool):
            return body if test else orelse
        return self.merge([(test, body), (z3.Not(test), orelse)])

    def expr_Call(self, node, state):
        func = self.expr(node.func, state)
        arguments = [self.expr(arg, state) for arg in node.args]
        keywords = {kw.arg: self.expr(kw.value, state) for kw in node.keywords or [] if kw.arg}
        if isinstance(func, Builtin):
            return self.builtin(func.name, node, arguments, state)
        if isinstance(func, Bound):
            if isinstance(func.receiver, Logger):
                state.logs = (*state.logs, (func.name, node))
                return None
            if isinstance(func.receiver, Problem) and func.name == "to_response":
                return Response(func.receiver.status)
        if isinstance(func, ClassRef):
            if func.qname == PROBLEM:
                return Problem(keywords.get("status_code", 500))
            if func.qname == RESPONSE:
                return Response(keywords.get("status_code", 200))
            if func.qname in self.universe:
                return Exc(self.universe[func.qname])
            return OPAQUE
        if isinstance(func, FuncRef) and func.node.root().name in self.project.modules:
            outcomes = self.call(func.node, arguments, keywords, (), state.logs)
            if any(outcome.kind == "raise" for outcome in outcomes):
                raise Unsupported("callee raises")
            logs = {outcome.logs for outcome in outcomes}
            if len(logs) > 1:
                raise Unsupported("callee logs conditionally")
            if logs:
                state.logs = logs.pop()
            return self.merge([(outcome.cond, outcome.value) for outcome in outcomes])
        return OPAQUE

    def builtin(self, name, node, arguments, state):
        if name in {"sys.exception"}:
            if self.exception is None:
                raise Unsupported("no active exception")
            return self.exception
        if name == "isinstance" and len(arguments) == 2:
            value, kinds = arguments
            if not isinstance(value, Exc):
                return OPAQUE
            kinds = kinds.items if isinstance(kinds, Tuple) else (kinds,)
            if not all(isinstance(kind, ClassRef) for kind in kinds):
                return OPAQUE
            self.decide(node)
            return any(kind.qname in value.cls.ancestry for kind in kinds)
        if name == "type" and len(arguments) == 1 and isinstance(arguments[0], Exc):
            return TypeOf(arguments[0].cls)
        if name == "next" and node.args and isinstance(node.args[0], nodes.GeneratorExp):
            return self.first(node.args[0], arguments[1:], state)
        return OPAQUE

    def first(self, generator, default, state):
        if len(generator.generators) != 1:
            raise Unsupported("nested generator")
        comprehension = generator.generators[0]
        if not isinstance(comprehension.target, nodes.AssignName):
            raise Unsupported("generator target")
        items = self.expr(comprehension.iter, state)
        if not isinstance(items, Tuple):
            raise Unsupported("generator source")
        for item in items.items:
            inner = State({**state.env, comprehension.target.name: item}, state.cond, state.logs)
            tests = [self.truth(self.expr(test, inner)) for test in comprehension.ifs]
            if not all(isinstance(test, bool) for test in tests):
                raise Unsupported("symbolic generator filter")
            if all(tests):
                return self.expr(generator.elt, inner)
        if default:
            return default[0]
        raise Unsupported("next() exhausts")

    def merge(self, choices):
        """One value for alternatives guarded by conditions."""
        choices = [(cond, value) for cond, value in choices]
        values = [value for _, value in choices]
        if not choices:
            return None
        if all(value == values[0] and not is_symbolic(value) for value in values):
            return values[0]
        if all(isinstance(value, (int, z3.ArithRef)) and not isinstance(value, bool) for value in values):
            merged = as_z3(values[-1])
            for cond, value in reversed(choices[:-1]):
                merged = z3.If(cond, as_z3(value), merged)
            return merged
        for kind in (Problem, Response):
            if all(isinstance(value, kind) for value in values):
                return kind(self.merge([(cond, value.status) for cond, value in choices]))
        if all(isinstance(value, Tuple) and len(value.items) == len(values[0].items) for value in values):
            return Tuple(tuple(self.merge([(cond, value.items[i]) for cond, value in choices]) for i in range(len(values[0].items))))
        raise Unsupported("alternatives of different kinds")


def with_status(outcome: Outcome) -> Any:
    value = outcome.value
    if isinstance(value, (Problem, Response)):
        return value.status
    raise Unsupported("callback returns no response")
