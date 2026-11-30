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

``size`` is the length of what the function returns, rendered on one line
without comments: a small value is easy to inline, a large block of
configuration is a reasonable thing to give its own name.
"""

from dataclasses import dataclass

from astroid import nodes

from flowcheck.syntax import FUNCTION, call_arguments

LOW = frozenset({"forwards", "constant", "constructor", "repackage"})


@dataclass(frozen=True)
class Contribution:
    kind: str  # forwards, constant, constructor, repackage or work
    size: int  # characters of the returned expression (0 for work)
    callers: tuple[str, ...]  # functions or modules calling it, one per call site
    referenced: bool  # also used as a value (callback, registration)

    @property
    def low(self) -> bool:
        return self.kind in LOW


def classify(project) -> dict[str, Contribution]:
    calls, references = usages(project)
    return {
        name: Contribution(
            found := kind(project, function),
            returned_size(function) if found != "work" else 0,
            tuple(calls.get(name, ())),
            name in references,
        )
        for name, function in project.functions.items()
    }


def kind(project, function) -> str:
    body = [
        statement
        for statement in function.body
        if not (
            isinstance(statement, nodes.Expr)
            and isinstance(statement.value, nodes.Const)
        )
    ]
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


def returned_size(function) -> int:
    for statement in function.body:
        if isinstance(statement, nodes.Return) and statement.value is not None:
            return len(statement.value.as_string())
    return 0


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
    return bool(values) and all(
        isinstance(v, nodes.Name) and v.name in parameters for v in values
    )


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
