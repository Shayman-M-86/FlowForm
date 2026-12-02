"""R3: what a file may contain, given its role (roles are declared in
``architecture.toml``). Which files exist and who imports them are declared
rules there too; this module holds the content rules that need code."""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite, ModuleSite

ROUTES_CONTENT = rule(
    "FF-R3-009",
    root_cause="R3",
    severity="error",
    paths=a.patterns("routes"),
    detection="A routes module defines a top-level function that is not a route handler",
    message="Routes modules hold route handlers and their router, not other functions.",
    suggestion="Move the function to the feature's service, or to dependencies.py if it wires a dependency.",
)


@ROUTES_CONTENT.check(FunctionSite)
def routes_content(site, ctx):
    function = site.node
    if not isinstance(function.parent, nodes.Module):
        return  # nested helpers inside a handler belong to it
    decorators = function.decorators.nodes if function.decorators else []
    targets = {ctx.project.resolve(d.func if isinstance(d, nodes.Call) else d) for d in decorators}
    if not targets & v.HTTP_DECORATORS:
        yield hit(
            function,
            f"{function.name} is not decorated as a route handler",
            anchor=f"def {function.name}",
        )


UNCLASSIFIED = rule(
    "FF-R3-012",
    root_cause="R3",
    severity="warning",
    detection="A file under app/ that matches none of the role patterns in architecture.toml, so no architectural rule can say where it belongs",
    message="This file has no architectural role: the architecture does not say what it is for.",
    suggestion="Add a role pattern for it under [roles] in packages/flowcheck/src/flowcheck/architecture.toml, or move it to where its role is declared.",
)


@UNCLASSIFIED.check(ModuleSite)
def unclassified(site, ctx):
    if a.role(site.path):
        return
    roles = sorted({role for _, role in a.ROLES})
    yield hit(
        site.node,
        f"{site.path} matches none of the {len(a.ROLES)} role patterns in architecture.toml",
        f"Roles available: {', '.join(roles)}",
        anchor=f"unclassified {site.path}",
    )
