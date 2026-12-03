"""N: conventions that make equivalent components read the same way.

FF-N-001  service and repository functions take their parameters in one order:
          the session, the acting user, the ids of the resources involved, then
          the operation's data. The session and the actor are the execution
          context; resource ids say what is acted on; data says how.

Parameters are classified by their annotations: a session by its type, the
actor and resource ids by the identities declared in system.toml (an identity
whose entity is "user" is the actor), everything else as data.
"""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite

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
    if names & v.ASYNC_SESSIONS:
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
