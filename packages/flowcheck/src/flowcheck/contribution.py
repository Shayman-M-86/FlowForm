"""Abstraction contribution: what each function adds to the operation it is part of.

A function earns its place by doing something: deciding, validating, managing
a lifecycle, performing I/O. Some functions only pass things through:

    forwards     returns a call that passes its parameters on unchanged
    constant     returns a value built without its parameters or any call
    constructor  returns one object construction from parameters and constants
    repackage    returns its parameters regrouped in a tuple, list or dict

Anything else counts as ``work``. A low-contribution function is a candidate
for removal when exactly one place calls it and nothing passes it around as a
value (a callback handed to a framework is not an abstraction layer).

``return_tokens`` measures the returned expression. ``body_tokens`` and
``steps`` measure the executable body. Layout, comments and docstrings do not
count, and descriptive names cost the same as short names. ``size`` and
``body_size`` retain normalized characters for inspection only.

Delegation costs less when a helper encapsulates more syntax, does more work,
or is reused. This is a continuous reading-cost estimate, not permission to
extract a function or a rule against single-caller helpers.
"""

from dataclasses import dataclass

from astroid import nodes

from flowcheck.size import Size, measure
from flowcheck.syntax import FUNCTION, call_arguments

LOW = frozenset({"forwards", "constant", "constructor", "repackage"})
INLINE_TOKENS = 20  # also the small-expression budget used by FF-R1-002


@dataclass(frozen=True)
class Contribution:
    kind: str  # forwards, constant, constructor, repackage or work
    size: int  # characters of the returned expression (0 for work)
    callers: tuple[str, ...]  # functions or modules calling it, one per call site
    referenced: bool  # also used as a value (callback, registration)
    body_size: int  # executable body, without signatures, comments or docstrings
    steps: int  # decisions and operations; a guarded raise is one check
    body_tokens: int  # layout- and identifier-length-independent body size
    return_tokens: int  # returned expression, for small-value wrappers

    @property
    def low(self) -> bool:
        return self.kind in LOW

    @property
    def delegation_cost(self) -> float:
        if self.referenced:
            return 0.0  # callback contracts are not implementation hops
        substance = max(1, self.steps, self.body_tokens / INLINE_TOKENS)
        return 1 / (substance * max(1, len(self.callers)))


def classify(project) -> dict[str, Contribution]:
    calls, references = usages(project)
    found = {}
    for name, function in project.functions.items():
        category = kind(project, function)
        expression = returned_size(function) if category != "work" else Size(0, 0)
        found[name] = Contribution(
            category,
            expression.characters,
            tuple(calls.get(name, ())),
            name in references,
            *substance(function),
            expression.tokens,
        )
    return found


def substance(function) -> tuple[int, int, int]:
    """Code hidden by a call. Formatting, annotations and docstrings add none.

    An if/raise pair is one validation step, not two operations. Returning an
    input unchanged or binding a literal/alias adds no step of its own.
    """
    body = [statement for statement in function.body if not (isinstance(statement, nodes.Expr) and isinstance(statement.value, nodes.Const))]
    size = measure("\n".join(statement.as_string() for statement in body))
    steps = 0
    for node in function.nodes_of_class(nodes.NodeNG):
        if node.scope() is not function or not getattr(node, "is_statement", False):
            continue
        if isinstance(node, nodes.Raise) and any(isinstance(parent, nodes.If) for parent in node.node_ancestors() if parent.scope() is function):
            continue
        if isinstance(node, (nodes.Return, nodes.Assign, nodes.AnnAssign, nodes.Expr)):
            if node.value is None or isinstance(node.value, (nodes.Const, nodes.Name)):
                continue
        if isinstance(node, (nodes.Pass, *FUNCTION, nodes.ClassDef)):
            continue
        steps += 1
    return size.characters, steps, size.tokens


def kind(project, function) -> str:
    body = [statement for statement in function.body if not (isinstance(statement, nodes.Expr) and isinstance(statement.value, nodes.Const))]
    if len(body) != 1 or not isinstance(body[0], nodes.Return) or body[0].value is None:
        return "work"
    value = body[0].value
    parameters = {arg.name for arg in function.args.arguments} - {"self", "cls"}
    every_argument = {arg.name for arg in function.args.arguments}
    if isinstance(value, nodes.Call):
        arguments = call_arguments(value)
        names = [arg.name for arg in arguments if isinstance(arg, nodes.Name)]
        if parameters and len(names) == len(arguments) and set(names) == parameters:
            return "forwards"
        if not parameters and not arguments and not value.keywords:
            return "forwards"
        if constructs(project, value, parameters):
            return "constructor"
        return "work"
    if isinstance(value, (nodes.Tuple, nodes.List, nodes.Dict)):
        if inert(value, every_argument):
            return "constant"
        if parameters and elements_are(value, parameters):
            return "repackage"
        return "work"
    if inert(value, every_argument) and not isinstance(value, nodes.Name):
        return "constant"
    return "work"


def returned_size(function) -> Size:
    for statement in function.body:
        if isinstance(statement, nodes.Return) and statement.value is not None:
            return measure(statement.value.as_string())
    return Size(0, 0)


def constructs(project, call: nodes.Call, parameters: set[str]) -> bool:
    """One construction whose arguments are parameters, constants or nested
    constructions of the same kind."""
    target = project.resolve(call.func)
    leaf = target.rsplit(".", 1)[-1] if target else ""
    if not (target in project.classes or leaf[:1].isupper()):
        return False
    for argument in [*call.args, *(k.value for k in call.keywords or [])]:
        if isinstance(argument, nodes.Call):
            if not constructs(project, argument, parameters):
                return False
        elif not inert(argument, set()):
            return False
    return True


def inert(node, forbidden: set[str]) -> bool:
    """Built from constants, names and attributes only: no calls, no logic,
    and none of the ``forbidden`` names (parameters, for a constant)."""
    for child in node.nodes_of_class(nodes.NodeNG):
        if isinstance(child, nodes.Name) and child.name in forbidden:
            return False
        if isinstance(
            child,
            (
                nodes.Call,
                nodes.BinOp,
                nodes.BoolOp,
                nodes.Compare,
                nodes.IfExp,
                nodes.Lambda,
                nodes.Await,
                *comprehensions(),
            ),
        ):
            return False
    return True


def elements_are(node, parameters: set[str]) -> bool:
    if isinstance(node, nodes.Dict):
        values = [value for _, value in node.items]
    else:
        values = list(node.elts)
    return bool(values) and all(isinstance(v, nodes.Name) and v.name in parameters for v in values)


def comprehensions():
    return (nodes.ListComp, nodes.SetComp, nodes.DictComp, nodes.GeneratorExp)


def usages(project) -> tuple[dict[str, list[str]], set[str]]:
    """Call sites per function (by calling scope), and functions used as values."""
    calls: dict[str, list[str]] = {}
    references: set[str] = set()
    for tree in project.modules.values():
        for node in tree.nodes_of_class((nodes.Name, nodes.Attribute)):
            target = project.resolve(node)
            if target not in project.functions:
                continue
            parent = node.parent
            if isinstance(parent, nodes.Call) and parent.func is node:
                scope = node.scope()
                while not isinstance(scope, (*FUNCTION, nodes.Module)):
                    scope = scope.parent.scope()
                calls.setdefault(target, []).append(scope.qname())
            elif not isinstance(parent, nodes.Decorators):
                references.add(target)
    return calls, references
