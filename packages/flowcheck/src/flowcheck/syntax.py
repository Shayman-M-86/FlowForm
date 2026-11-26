"""Small Astroid helpers shared by checks and models."""

from astroid import nodes

from flowcheck import vocabulary as v

FUNCTION = (nodes.FunctionDef, nodes.AsyncFunctionDef)


def unawait(node):
    return node.value if isinstance(node, nodes.Await) else node


def body_call(statement) -> nodes.Call | None:
    """The call a statement evaluates directly, looking through ``await``."""
    call = unawait(getattr(statement, "value", None))
    return call if isinstance(call, nodes.Call) else None


def call_arguments(call: nodes.Call) -> list[nodes.NodeNG]:
    return [*call.args, *(keyword.value for keyword in call.keywords)]


def parameters(function) -> list[tuple[nodes.AssignName, nodes.NodeNG | None]]:
    """Named parameters with their annotations, aligned.

    ``Arguments.arguments`` interleaves ``*args``; zipping it with the
    annotation lists misaligns keyword-only parameters, so never do that.
    """
    signature = function.args
    return [
        *zip(signature.posonlyargs, signature.posonlyargs_annotations),
        *zip(signature.args or [], signature.annotations),
        *zip(signature.kwonlyargs, signature.kwonlyargs_annotations),
    ]


def annotation_of(function, name: str):
    return next(
        (hint for argument, hint in parameters(function) if argument.name == name),
        None,
    )


def definition(project, node):
    """The single local or module-level definition a name refers to, if any."""
    if isinstance(node, nodes.Name):
        _, definitions = node.lookup(node.name)
        if len(definitions) == 1 and not isinstance(
            definitions[0], (nodes.ImportFrom, nodes.Import)
        ):
            return definitions[0]
    symbol = project.resolve(node)
    module, _, name = symbol.rpartition(".")
    definitions = (
        project.modules[module].locals.get(name, [])
        if module in project.modules
        else []
    )
    return definitions[0] if len(definitions) == 1 else None


def path_slots(path: str) -> dict[str, str]:
    """Route path parameter names mapped to their declared type ('' if none)."""
    return {name: kind for name, kind in v.PATH_SLOTS.findall(path)}
