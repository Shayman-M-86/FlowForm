"""R3: what a file may contain, given its role (roles are declared in
``architecture.toml``). Which files exist and who imports them are declared
rules there too; this module holds the content rules that need code."""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite, ModuleSite, ProjectSite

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
    suggestion="Add a role pattern for it under [roles] in ../tools/flowcheck/src/flowcheck/architecture.toml, or move it to where its role is declared.",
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


SERVICE_WIRING = rule(
    "FF-R3-018",
    root_cause="R3",
    severity="error",
    detection="A class in a feature service module that does not subclass FeatureService with a dependency_key, or that create_app does not hold in a variable named after that key and pass to provide_services",
    message="This feature service class is not set up the way routes receive it.",
    suggestion=(
        "Subclass FeatureService (app/api/services.py) and set dependency_key to the route parameter name. "
        "In create_app's feature services stage, write `<dependency_key> = ServiceClass(...)` and pass that variable to provide_services."
    ),
)


def dependency_key(cls: nodes.ClassDef) -> str | None:
    """The string literal the class body assigns to dependency_key, if any."""
    for statement in cls.body:
        if isinstance(statement, nodes.Assign):
            targets, value = statement.targets, statement.value
        elif isinstance(statement, nodes.AnnAssign) and statement.value is not None:
            targets, value = [statement.target], statement.value
        else:
            continue
        named = any(isinstance(t, nodes.AssignName) and t.name == a.FEATURE_SERVICE_KEY for t in targets)
        if named and isinstance(value, nodes.Const) and isinstance(value.value, str):
            return value.value
    return None


def service_wiring_in_factory(project) -> tuple[dict[str, set[str]], set[str]]:
    """In create_app: the variables each class is constructed into, and the
    variables passed to provide_services."""
    constructed: dict[str, set[str]] = {}
    registered: set[str] = set()
    factory = project.functions.get(a.APP_FACTORY)
    if factory is None:
        return constructed, registered
    for assign in factory.nodes_of_class(nodes.Assign):
        target = assign.targets[0] if len(assign.targets) == 1 else None
        if isinstance(target, nodes.AssignName) and isinstance(assign.value, nodes.Call):
            constructed.setdefault(project.resolve(assign.value.func), set()).add(target.name)
    for call in factory.nodes_of_class(nodes.Call):
        if project.resolve(call.func) == a.PROVIDE_SERVICES:
            registered |= {arg.name for arg in call.args if isinstance(arg, nodes.Name)}
    return constructed, registered


@SERVICE_WIRING.check(ProjectSite)
def service_wiring(_site, ctx):
    project = ctx.project
    constructed, registered = service_wiring_in_factory(project)
    for qualified, cls in project.classes.items():
        if not isinstance(cls.parent, nodes.Module) or a.role(project.paths[cls.root().name]) != "service":
            continue
        anchor = f"service wiring {qualified}"
        if a.FEATURE_SERVICE not in project.ancestors(qualified):
            yield hit(cls, f"{cls.name} is a class in a feature service module but does not subclass FeatureService", anchor=anchor)
            continue
        key = dependency_key(cls)
        if key is None:
            yield hit(cls, f"{cls.name} does not set {a.FEATURE_SERVICE_KEY} to a string", anchor=anchor)
            continue
        names = constructed.get(qualified, set())
        if not names:
            yield hit(cls, f"create_app never constructs {cls.name}", anchor=anchor)
        elif key not in names:
            held = ", ".join(sorted(names))
            yield hit(cls, f"create_app holds {cls.name} in {held}, not in a variable named {key} (its {a.FEATURE_SERVICE_KEY})", anchor=anchor)
        elif key not in registered:
            yield hit(cls, f"create_app constructs {key} but does not pass it to provide_services", anchor=anchor)
