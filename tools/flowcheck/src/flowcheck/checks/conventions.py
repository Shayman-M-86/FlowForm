"""N: conventions that make equivalent components read the same way.

FF-N-001  service and repository functions take their parameters in one order:
          the session, the acting user, the ids of the resources involved, then
          the operation's data. The session and the actor are the execution
          context; resource ids say what is acted on; data says how.
FF-N-002  repository statements are built once, at import: a repository
          function executes a module-level statement with its values as
          execution parameters, rather than building or extending one per call.

Parameters are classified by their annotations: a session by its type, the
actor and resource ids by the identities declared in system.toml (an identity
whose entity is "user" is the actor), everything else as data.
"""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite
from flowcheck.syntax import FUNCTION

ORDER = ("session", "actor", "resource", "data")
ROLES = frozenset({"service", "repository"})

PARAMETER_ORDER = rule(
    "FF-N-001",
    root_cause=None,
    severity="warning",
    detection="A service or repository function whose parameters are not in the order session, acting user, resource ids, data (classified by annotation and the identities in system.toml)",
    message="This function's parameters are not in the project's order: session, acting user, resource ids, then data.",
    suggestion="Reorder the parameters (and its callers' arguments) to session, actor, resource ids, data, so equivalent functions read the same way.",
)


def kind(ctx, annotation) -> str:
    if annotation is None:
        return "data"
    names = {
        ctx.project.resolve(node)
        for node in [annotation, *annotation.nodes_of_class((nodes.Name, nodes.Attribute))]
        if isinstance(node, (nodes.Name, nodes.Attribute))
    }
    if names & (v.ASYNC_SESSIONS | v.POSTGRES_CONNECTIONS):
        return "session"
    identity = ctx.system.identity_of(annotation)
    if identity:
        return "actor" if ctx.system.declared.identities[identity].entity == "user" else "resource"
    return "data"


@PARAMETER_ORDER.check(FunctionSite)
def parameter_order(site, ctx):
    if a.role(ctx.project.paths[site.node.root().name]) not in ROLES:
        return
    arguments = site.node.args
    pairs = [
        (argument, annotation)
        for argument, annotation in zip(
            [*(arguments.posonlyargs or []), *(arguments.args or [])],
            [*(arguments.posonlyargs_annotations or []), *(arguments.annotations or [])],
            strict=True,
        )
        if argument.name not in {"self", "cls"}
    ]
    classified = [(argument.name, kind(ctx, annotation)) for argument, annotation in pairs]
    ranks = [ORDER.index(found) for _, found in classified]
    if ranks == sorted(ranks):
        return
    expected = sorted(classified, key=lambda item: ORDER.index(item[1]))
    yield hit(
        site.node,
        f"{site.node.name}({', '.join(f'{name}: {found}' for name, found in classified)})",
        f"Expected order: {', '.join(name for name, _ in expected)}",
    )


PRECONSTRUCTED = rule(
    "FF-N-002",
    root_cause=None,
    severity="warning",
    paths=(*a.patterns("repository"), "app/api/**/repository.py"),
    detection="A repository function that runs per call (a coroutine, or a helper one reaches) builds a SQLAlchemy statement or extends a module-level one, directly or through a helper in another module",
    message="This repository code builds a SQL statement on every call.",
    suggestion=(
        "Build the whole statement once at module scope, directly above the function that runs it, with named bindparam() "
        "placeholders, and pass the values when executing it. Build each of a few known shapes and choose one with plain "
        "control flow; for a genuinely dynamic statement, suppress this with the reason."
    ),
)

# SQLAlchemy callables that build part of a statement (``sqlalchemy.func.*`` too).
CONSTRUCTORS = frozenset(
    {
        "select", "insert", "update", "delete", "exists", "union", "union_all", "text", "literal", "literal_column",
        "column", "bindparam", "and_", "or_", "not_", "case", "cast", "type_coerce", "tuple_", "lambda_stmt",
        "null", "true", "false", "aliased", "selectinload", "joinedload", "subqueryload", "load_only", "defer",
        "undefer", "raiseload", "contains_eager", "with_expression",
    }
)  # fmt: skip
# Generative methods that copy a statement with a change.
GENERATIVE = frozenset(
    {
        "where", "filter", "filter_by", "join", "outerjoin", "select_from", "values", "returning", "options",
        "order_by", "group_by", "having", "limit", "offset", "with_for_update", "execution_options", "params",
        "cte", "add_cte", "add_columns", "with_only_columns", "on_conflict_do_update", "on_conflict_do_nothing",
        "from_select", "scalar_subquery", "subquery", "union", "distinct", "correlate",
    }
)  # fmt: skip


def constructor(call: nodes.Call, ctx) -> bool:
    target = ctx.project.resolve(call.func)
    return target.startswith("sqlalchemy.") and (target.rpartition(".")[2] in CONSTRUCTORS or target.startswith("sqlalchemy.func."))


def chain_root(call: nodes.Call):
    """The expression a chain of method calls starts from: ``select(X)`` in ``select(X).where(...).limit(1)``."""
    node = call
    while isinstance(node, nodes.Call) and isinstance(node.func, nodes.Attribute):
        node = node.func.expr
    return node


def module_statement(name: nodes.Name, ctx) -> bool:
    """Whether the name is a module-level statement: assigned at module scope from
    a statement constructor, a module-level function, or another such name."""
    _, definitions = name.lookup(name.name)
    if len(definitions) != 1 or not isinstance(definitions[0], nodes.AssignName):
        return False
    assignment = definitions[0].parent
    if not isinstance(assignment, nodes.Assign) or not isinstance(assignment.parent, nodes.Module):
        return False
    root = chain_root(assignment.value) if isinstance(assignment.value, nodes.Call) else assignment.value
    if isinstance(root, nodes.Name):
        return root.name != name.name and module_statement(root, ctx)
    if isinstance(root, nodes.Call):
        if constructor(root, ctx):
            return True
        _, found = root.func.lookup(root.func.name) if isinstance(root.func, nodes.Name) else (None, [])
        return len(found) == 1 and isinstance(found[0], FUNCTION) and isinstance(found[0].parent, nodes.Module)
    return False


def construction(call: nodes.Call, ctx) -> bool:
    if constructor(call, ctx):
        return True
    if not (isinstance(call.func, nodes.Attribute) and call.func.attrname in GENERATIVE):
        return False
    root = chain_root(call)
    if isinstance(root, nodes.Call):
        return constructor(root, ctx)
    return isinstance(root, nodes.Name) and module_statement(root, ctx)


def constructions(function, ctx) -> list[nodes.Call]:
    """The outermost statement-building calls in the function's own body."""
    found = [call for call in function.nodes_of_class(nodes.Call, skip_klass=FUNCTION) if construction(call, ctx)]
    chosen = set(map(id, found))

    def nested(call):
        parent = call.parent
        while parent is not None and parent is not function:
            if id(parent) in chosen:
                return True
            parent = parent.parent
        return False

    return [call for call in found if not nested(call)]


def runtime_chains(module: nodes.Module, ctx) -> dict[str, tuple[str, ...]]:
    """Module functions that run per call: each coroutine, and each module
    function one reaches, with the path from the coroutine. A function only
    module-level code calls (a statement builder) runs once, at import."""
    functions = {node.name: node for node in module.body if isinstance(node, FUNCTION)}
    chains: dict[str, tuple[str, ...]] = {name: (name,) for name, node in functions.items() if isinstance(node, nodes.AsyncFunctionDef)}
    pending = list(chains)
    while pending:
        caller = pending.pop()
        for call in functions[caller].nodes_of_class(nodes.Call, skip_klass=FUNCTION):
            target = ctx.project.resolve(call.func)
            module_name, _, callee = target.rpartition(".")
            if module_name == module.name and callee in functions and callee not in chains:
                chains[callee] = (*chains[caller], callee)
                pending.append(callee)
    return chains


def foreign_builder(call: nodes.Call, ctx, module: str) -> str:
    """The qualified name of a function in another app module that this call
    reaches and that builds a statement, or ""."""
    target = ctx.project.resolve(call.func)
    module_name, _, name = target.rpartition(".")
    if not module_name.startswith(a.APP + ".") or module_name == module or module_name not in ctx.project.modules:
        return ""
    found = ctx.project.modules[module_name].locals.get(name, [])
    if len(found) == 1 and isinstance(found[0], nodes.FunctionDef) and constructions(found[0], ctx):
        return target
    return ""


@PRECONSTRUCTED.check(FunctionSite)
def preconstructed(site, ctx):
    node = site.node
    if not isinstance(node.parent, nodes.Module):
        return
    chain = runtime_chains(node.parent, ctx).get(node.name)
    if chain is None:
        return
    reached = " -> ".join(chain)
    for call in constructions(node, ctx):
        # Named by the function: a hit inside a comprehension has no qualified scope of its own.
        yield hit(call, f"{reached} builds {call.as_string()[:120]}", symbol=node.qname())
    for call in node.nodes_of_class(nodes.Call, skip_klass=FUNCTION):
        if builder := foreign_builder(call, ctx, site.module):
            yield hit(call, f"{reached} calls {builder}, which builds a statement", symbol=node.qname())
