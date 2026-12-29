"""System-level rules: the code held to its declared contracts (system.py,
system.toml).

R3 (where data and effects belong)
    FF-R3-013  an endpoint with no operation contract, or a contract with no endpoint
    FF-R3-014  an endpoint's database effects differ from its contract's
    FF-R3-015  one identity passed where another is expected
    FF-R3-016  an identity stored in a store it may not be in

R5 (guarantees)
    FF-R5-009  a required guarantee not established before the handler's work
    FF-R5-010  a secret or sensitive field sent to the client
    FF-R5-011  a required guarantee nothing can establish
"""

from astroid import nodes

from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite, ProjectSite

UNDECLARED_OPERATION = rule(
    "FF-R3-013",
    root_cause="R3",
    severity="warning",
    detection="A mounted endpoint with no operation contract in system.toml, or a contract naming no mounted endpoint",
    message="This operation's contract is missing or stale: the system model does not say what it requires, does or produces.",
    suggestion='Add (or update) its [operations."METHOD /path"] entry in ../tools/flowcheck/src/flowcheck/system.toml.',
)

EFFECT_MISMATCH = rule(
    "FF-R3-014",
    root_cause="R3",
    severity="warning",
    detection="An endpoint whose handler (and everything it runs) reads or writes tables its contract does not declare, or does not perform an effect its contract declares",
    message="This endpoint's database effects differ from its declared contract.",
    suggestion="Declare the effect in its contract if it is intended, or remove it from the code (or the contract) if not.",
)

IDENTITY_MISMATCH = rule(
    "FF-R3-015",
    root_cause="R3",
    severity="error",
    detection="A call passes a value with one declared identity (from its parameter or field annotation) to a parameter or field declared with another: a survey id where a project id is expected",
    message="This passes one kind of identifier where another is expected.",
    suggestion="Pass the identifier the parameter expects; if the two really are the same entity, give them the same id type.",
)

IDENTITY_OUTSIDE_STORE = rule(
    "FF-R3-016",
    root_cause="R3",
    severity="error",
    detection="An ORM column holds an identity that system.toml does not allow in that model's store (a person's id in the response database)",
    message="This column stores an identity that may not be held in this store.",
    suggestion="Keep the identity in the stores it is declared for; reference it indirectly (an opaque id owned by the allowed store) if the link is needed.",
)

GUARANTEE_NOT_ESTABLISHED = rule(
    "FF-R5-009",
    root_cause="R5",
    severity="error",
    detection="An endpoint whose contract requires a guarantee that nothing establishes before its work: no entry point running before the handler establishes it, and no call in the handler that every path passes does",
    message="This operation can run without a guarantee its contract requires.",
    suggestion="Establish the guarantee before the work (a guard or middleware, or a call on every path), or correct the contract.",
)

SENSITIVE_EXPOSURE = rule(
    "FF-R5-010",
    root_cause="R5",
    severity="error",
    detection="An endpoint's response schema (nested schemas included) has a field whose identity is declared secret, or whose name is declared sensitive",
    message="This response sends a field that must never reach the client.",
    suggestion="Leave the field out of the response schema (a separate read model if needed).",
)

UNSATISFIABLE = rule(
    "FF-R5-011",
    root_cause="R5",
    severity="warning",
    detection="An operation requires a guarantee that no operation declares it establishes and no existing function establishes (including a declared establisher that no longer exists)",
    message="This operation requires a guarantee nothing in the system can establish, so it can never run as declared.",
    suggestion="Add the operation (or function) that establishes it, declare it under `establishes` where it is established, or fix the guarantee's `established_by`.",
)


def system(ctx):
    return ctx.system


def handler_node(ctx, endpoint):
    return ctx.project.functions[endpoint.handler]


@UNDECLARED_OPERATION.check(ProjectSite)
def undeclared_operation(_site, ctx):
    model = system(ctx)
    contracts = model.declared.contracts
    for key, endpoint in model.endpoints.items():
        if key not in contracts:
            yield hit(
                handler_node(ctx, endpoint),
                f"{key} is mounted (handler {endpoint.handler})",
                "system.toml has no [operations] entry for it",
                anchor=f"undeclared {key}",
            )
    stale = sorted(set(contracts) - set(model.endpoints))
    if stale and model.endpoints:
        anchor = handler_node(ctx, next(iter(model.endpoints.values()))).root()
        for key in stale:
            yield hit(anchor, f"system.toml declares {key}", "No mounted endpoint matches it", anchor=f"stale {key}")


@EFFECT_MISMATCH.check(ProjectSite)
def effect_mismatch(_site, ctx):
    model = system(ctx)
    for key, endpoint in model.endpoints.items():
        contract = model.declared.contracts.get(key)
        if contract is None:
            continue
        performed = model.effects(endpoint)
        undeclared = sorted(set(performed) - set(contract.effects))
        missing = sorted(set(contract.effects) - set(performed))
        if not undeclared and not missing:
            continue
        evidence = []
        for effect in undeclared:
            first = performed[effect][0]
            evidence.append(f"Performs {effect} undeclared: {first.describe()} in {first.function} (line {first.line})")
        for effect in missing:
            evidence.append(f"Declares {effect}, which nothing it runs performs")
        yield hit(handler_node(ctx, endpoint), *evidence, anchor=f"effects {key} {undeclared} {missing}")


def argument_identity(model, function, argument) -> str:
    """The declared identity of an argument: a parameter's annotation, or a
    field of a parameter whose class declares it."""
    if isinstance(argument, nodes.Name):
        for arg, annotation in zip(function.args.args or [], function.args.annotations or [], strict=False):
            if arg.name == argument.name:
                return model.identity_of(annotation)
    if isinstance(argument, nodes.Attribute) and isinstance(argument.expr, nodes.Name):
        for arg, annotation in zip(function.args.args or [], function.args.annotations or [], strict=False):
            if arg.name == argument.expr.name and annotation is not None:
                cls = model.project.classes.get(model.project.resolve(annotation))
                if cls is not None:
                    for item in cls.body:
                        if isinstance(item, nodes.AnnAssign) and getattr(item.target, "name", "") == argument.attrname:
                            return model.identity_of(item.annotation)
    return ""


def expected_identities(model, call) -> dict:
    """Argument node -> (the parameter or field it binds, its declared identity)."""
    project = model.project
    target = project.resolve(call.func)
    found = {}
    if target in project.functions:
        callee = project.functions[target]
        names = [arg.name for arg in callee.args.args or []]
        hints = dict(zip(names, callee.args.annotations or [], strict=False))
        if names and names[0] in {"self", "cls"} and isinstance(callee.parent, nodes.ClassDef):
            names = names[1:]
        for argument, name in zip(call.args, names, strict=False):
            found[argument] = (name, model.identity_of(hints.get(name)))
        for keyword in call.keywords or []:
            if keyword.arg in hints:
                found[keyword.value] = (keyword.arg, model.identity_of(hints[keyword.arg]))
    elif target in project.classes:
        fields = {
            item.target.name: item.annotation
            for item in project.classes[target].body
            if isinstance(item, nodes.AnnAssign) and isinstance(item.target, nodes.AssignName)
        }
        for keyword in call.keywords or []:
            if keyword.arg in fields:
                found[keyword.value] = (keyword.arg, model.identity_of(fields[keyword.arg]))
    return found


@IDENTITY_MISMATCH.check(FunctionSite)
def identity_mismatch(site, ctx):
    model = system(ctx)
    for call in ctx.project.calls[site.name]:
        for argument, (parameter, expected) in expected_identities(model, call).items():
            given = argument_identity(model, site.node, argument)
            if expected and given and expected != given:
                yield hit(
                    argument,
                    f"`{argument.as_string()}` is a {given} ({model.declared.identities[given].entity})",
                    f"{call.func.as_string()}() expects {parameter} to be a {expected} ({model.declared.identities[expected].entity})",
                )


@IDENTITY_OUTSIDE_STORE.check(ProjectSite)
def identity_outside_store(_site, ctx):
    model = system(ctx)
    for table in model.tables.values():
        cls = ctx.project.classes.get(table.model)
        if cls is None:
            continue  # an association table: its columns name no identity
        for column in table.columns:
            identity = model.declared.identities.get(column.identity)
            if identity is None or not identity.stores or table.store in identity.stores:
                continue
            node = next((item for item in cls.body if isinstance(item, nodes.AnnAssign) and getattr(item.target, "name", "") == column.name), cls)
            yield hit(
                node,
                f"{table.store}.{table.name}.{column.name} holds a {column.identity} ({identity.entity}, {identity.classification})",
                f"system.toml allows {column.identity} only in: {', '.join(identity.stores)}",
            )


@GUARANTEE_NOT_ESTABLISHED.check(ProjectSite)
def guarantee_not_established(_site, ctx):
    model = system(ctx)
    for key, endpoint in model.endpoints.items():
        contract = model.declared.contracts.get(key)
        if contract is None:
            continue
        established = model.established(endpoint)
        for needed in contract.requires:
            if needed in established:
                continue
            effects = ", ".join(sorted(model.effects(endpoint))) or "its response"
            yield hit(
                handler_node(ctx, endpoint),
                f"{key} -> {endpoint.handler} -> {effects}",
                f"Requires {needed}; established: {', '.join(f'{name} ({how})' for name, how in established.items()) or 'nothing'}",
                f"{needed} is established by {', '.join(model.declared.guarantees[needed].established_by) or 'no function'}, and none of them runs first",
                anchor=f"missing {needed} {key}",
            )


@SENSITIVE_EXPOSURE.check(ProjectSite)
def sensitive_exposure(_site, ctx):
    model = system(ctx)
    for key, endpoint in model.endpoints.items():
        for path, item, schema in model.exposure(endpoint):
            identity = model.declared.identities.get(item.identity)
            secret = identity is not None and identity.classification == "secret"
            named = any(word in item.name.lower() for word in model.declared.sensitive)
            if secret or named:
                cls = ctx.project.classes[schema]
                node = next(
                    (field for field in cls.body if isinstance(field, nodes.AnnAssign) and getattr(field.target, "name", "") == item.name), cls
                )
                why = f"its type is {item.identity}, declared secret" if secret else "its name is declared sensitive"
                yield hit(node, f"{key} responds with {path} ({cls.name}, line {item.line})", why, anchor=f"exposes {key} {path}")


@UNSATISFIABLE.check(ProjectSite)
def unsatisfiable(_site, ctx):
    model = system(ctx)
    for name, guarantee in model.declared.guarantees.items():
        missing = [function for function in guarantee.established_by if function not in ctx.project.functions]
        users = [
            contract.operation
            for contract in model.declared.contracts.values()
            if name in contract.requires and contract.operation in model.endpoints
        ]
        if not users:
            continue
        if missing or not model.establishable(name):
            endpoint = model.endpoints.get(users[0])
            if endpoint is None:
                continue
            reason = (
                f"its declared establisher {', '.join(missing)} does not exist"
                if missing
                else "no operation establishes it and no function is declared to"
            )
            yield hit(
                handler_node(ctx, endpoint), f"{', '.join(users)} require {name} ({guarantee.lifetime})", reason, anchor=f"unsatisfiable {name}"
            )
