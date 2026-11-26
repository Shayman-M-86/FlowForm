"""Small, explicit FlowForm rules; uncertainty is always a warning."""

from astroid import nodes

from flowcheck.model import Diagnostic, ordered
from flowcheck.path_parameters import analyse_path_parameters
from flowcheck.project import ASYNC_SESSIONS, FUNCTION, Project
from flowcheck.route_validation import analyse_route_validation
from flowcheck.semantic_rules import analyse_semantics

CLIENTS = {
    "httpx.AsyncClient",
    "httpx.Client",
    "sqlalchemy.ext.asyncio.create_async_engine",
    "sqlalchemy.ext.asyncio.async_sessionmaker",
    "sqlalchemy.create_engine",
}
READS = {"get", "get_grant", "fetch", "find", "load", "select", "scalar", "scalars"}


def unawait(node):
    return node.value if isinstance(node, nodes.Await) else node


def body_call(statement):
    value = getattr(statement, "value", None)
    call = unawait(value)
    return call if isinstance(call, nodes.Call) else None


def is_read(project, call):
    name = (
        getattr(call.func, "attrname", "") or project.resolve(call.func).split(".")[-1]
    )
    return project.operation(call) == "database" and (
        name in READS or name.startswith(("get_", "fetch_", "find_", "load_"))
    )


def simple_read(call):
    # Repeating a nested call or a mutable expression is not equivalent work.
    return all(
        isinstance(arg, (nodes.Name, nodes.Const))
        for arg in [*call.args, *(kw.value for kw in call.keywords)]
    )


def pass_through(function):
    if function.decorators or function.name.startswith("__") or len(function.body) != 1:
        return None
    statement = function.body[0]
    if not isinstance(statement, nodes.Return):
        return None
    call = body_call(statement)
    if call is None:
        return None
    parameters = {arg.name for arg in function.args.arguments} - {"self", "cls"}
    forwarded = [*call.args, *(kw.value for kw in call.keywords)]
    names = [arg.name for arg in forwarded if isinstance(arg, nodes.Name)]
    if (
        len(forwarded) == len(parameters)
        and len(names) == len(forwarded)
        and set(names) == parameters
    ):
        return call
    return None


def analyse(project: Project) -> list[Diagnostic]:
    findings: list[Diagnostic] = []

    def emit(rule, node, message, evidence, suggestion, *, error=False, symbol=None):
        scope = node.scope()
        name = symbol or (scope.qname() if hasattr(scope, "qname") else scope.name)
        module = node.root().name
        findings.append(
            Diagnostic(
                rule=rule,
                root_cause=rule.split("-")[1],
                path=project.paths[module],
                line=node.lineno or 1,
                column=(node.col_offset or 0) + 1,
                symbol=name.removeprefix(module + "."),
                message=message,
                evidence=tuple(evidence),
                severity="error" if error else "warning",
                confidence="confirmed" if error else "suspected",
                suggestion=suggestion,
                anchor=node.as_string(),
            )
        )

    # R3: HTTP execution must not leak into reusable capabilities or integrations.
    for module in sorted(project.modules):
        if module.startswith("app.capabilities."):
            forbidden = ("app.api", "app.workers", "litestar")
        elif module.startswith("app.integrations."):
            forbidden = ("app.features", "app.api", "app.workers")
        elif module.startswith("app.models."):
            forbidden = ("app.api", "app.features", "app.workers", "litestar")
        else:
            continue
        for imported in sorted(project.graph.find_modules_directly_imported_by(module)):
            if not any(
                imported == prefix or imported.startswith(prefix + ".")
                for prefix in forbidden
            ):
                continue
            for detail in project.graph.get_import_details(
                importer=module, imported=imported
            ):
                line = detail["line_number"]
                node = next(
                    (
                        item
                        for item in project.modules[module].nodes_of_class(
                            (nodes.Import, nodes.ImportFrom)
                        )
                        if item.lineno == line
                    ),
                    None,
                )
                if node:
                    emit(
                        "FF-R3-001",
                        node,
                        "Dependency crosses an execution boundary.",
                        [f"{module} imports {imported}"],
                        "Keep execution-specific wiring in api/ or workers/; extract only shared functionality.",
                        error=True,
                        symbol="<module>",
                    )

    # Long-lived application classes are identified by real startup construction,
    # not a suffix such as Service or Client. Errors, enums and models that core
    # happens to construct are ordinary values, never shared dependencies.
    startup_classes = {
        target
        for name, calls in project.calls.items()
        if name.startswith("app.core.")
        for call in calls
        if (target := project.resolve(call.func)) in project.classes
        and not project.is_value_type(target)
    }
    wrappers = {name: pass_through(fn) for name, fn in project.functions.items()}
    for name, function in project.functions.items():
        module = function.root().name
        calls = project.calls[name]
        feature_business = (
            module.startswith("app.features.") and ".routes" not in module
        )
        runtime_business = feature_business or module.startswith(
            ("app.workers.", "app.capabilities.")
        )
        repository = any(
            part in {"repository", "repositories"} for part in module.split(".")
        )

        # R1: require a chain of at least three unchanged forwarding functions.
        # A route-to-service delegation and a single repository wrapper are normal.
        if ".routes" not in module:
            chain, current = [], name
            while (
                current not in chain and (wrapper := wrappers.get(current)) is not None
            ):
                chain.append(current)
                current = project.resolve(wrapper.func)
            if len(chain) >= 3:
                emit(
                    "FF-R1-001",
                    function,
                    "Multiple unchanged delegation layers may be unnecessary.",
                    [" -> ".join([*chain, current])],
                    "Keep the function that owns the operation and remove forwarding layers without a contract.",
                )

        for call in calls:
            target = project.resolve(call.func)
            if runtime_business and (target in CLIENTS or target in startup_classes):
                emit(
                    "FF-R2-001",
                    call,
                    "Shared dependency is constructed inside a business operation.",
                    [
                        f"Resolved construction: {target}",
                        "core/ owns shared dependency construction.",
                    ],
                    "Construct the dependency at startup and inject the existing instance.",
                    error=True,
                )
            if feature_business and target.startswith(
                ("app.api.guards.permissions.", "app.api.extensions.authorization.")
            ):
                # Grant data and permission constants are ordinary typed inputs;
                # only calls performing permission resolution/verification count.
                if target.split(".")[-1] in {
                    "get_grant",
                    "read",
                    "verify_permissions",
                    "__call__",
                }:
                    emit(
                        "FF-R3-002",
                        call,
                        "Permission resolution or verification occurs in feature business logic.",
                        [
                            f"Call resolves to {target}",
                            "API guards own request authorization.",
                        ],
                        "Perform the check in the attached permission guard and pass the required context.",
                        error=True,
                    )
            if (
                repository
                and isinstance(call.func, nodes.Attribute)
                and call.func.attrname == "commit"
            ):
                if project.operation(call) == "database":
                    emit(
                        "FF-R3-003",
                        call,
                        "Repository commits a caller-owned transaction.",
                        [
                            f"{call.func.as_string()} uses a typed AsyncSession parameter."
                        ],
                        "Let the feature service or worker workflow decide when to commit.",
                        error=True,
                    )
            if feature_business and target in {
                "litestar.exceptions.HTTPException",
                "litestar.exceptions.PermissionDeniedException",
                "litestar.exceptions.NotFoundException",
            }:
                emit(
                    "FF-R3-004",
                    call,
                    "Feature business logic constructs an HTTP error.",
                    [f"Resolved exception: {target}"],
                    "Raise an application error and map it centrally in api/errors.py.",
                    error=True,
                )

        # R2: request resources stored on a startup-owned service outlive a request.
        if name.rpartition(".")[0] in startup_classes:
            parameters = dict(
                zip(
                    [arg.name for arg in function.args.arguments],
                    [
                        *function.args.posonlyargs_annotations,
                        *function.args.annotations,
                        *function.args.kwonlyargs_annotations,
                    ],
                )
            )
            for assignment in project.own_nodes(function, nodes.Assign):
                if (
                    isinstance(assignment.value, nodes.Name)
                    and project.resolve(parameters.get(assignment.value.name))
                    in ASYNC_SESSIONS
                    and any(
                        isinstance(target, nodes.AssignAttr)
                        and target.expr.as_string() == "self"
                        for target in assignment.targets
                    )
                ):
                    emit(
                        "FF-R2-002",
                        assignment,
                        "A shared instance retains a request-scoped database session.",
                        [
                            f"{name.rpartition('.')[0]} is constructed by core/.",
                            assignment.as_string(),
                        ],
                        "Pass the session to the operation that needs it; keep it out of shared instance state.",
                        error=True,
                    )

        # R4: only report an operation hidden behind a transformation name when
        # its result is discarded, including a known local call chain.
        if function.name.startswith(("normalize_", "format_", "serialize_", "parse_")):
            for statement in function.body:
                call = body_call(statement)
                if call is None:
                    continue
                unused = isinstance(statement, nodes.Expr)
                if isinstance(statement, nodes.Assign) and len(statement.targets) == 1:
                    target = statement.targets[0]
                    unused = isinstance(target, nodes.AssignName) and not any(
                        item.name == target.name
                        and (item.lineno or 0) > (statement.lineno or 0)
                        for item in function.nodes_of_class(nodes.Name)
                    )
                if unused:
                    target = project.resolve(call.func)
                    chain = (
                        (name, target)
                        if project.operation(call)
                        else project.operation_chain(target)
                    )
                    if chain:
                        emit(
                            "FF-R4-001",
                            call,
                            "A transformation helper hides an operation whose result is unused.",
                            [" -> ".join(chain)],
                            "Make I/O explicit in the owning workflow; remove an unused read after checking its purpose.",
                        )

        # R6/R9 retain straight-line fallback checks. Unknown calls, branches,
        # assignments to inputs, writes, refreshes and transaction boundaries
        # invalidate remembered work. This deliberately sacrifices recall.
        def scan_block(statements):
            reads: dict[str, nodes.Call] = {}
            read_results: set[str] = set()
            sequence: list[nodes.Call] = []

            def finish_sequence():
                if len(sequence) >= 3:
                    emit(
                        "FF-R9-001",
                        sequence[0],
                        "Several independent reads may allow query consolidation.",
                        [call.as_string() for call in sequence],
                        "Investigate a repository query returning the required data together; do not share an AsyncSession between concurrent tasks.",
                    )
                sequence.clear()

            for statement in statements:
                # A missing-result guard exits only the failing path. On the
                # continuing path it neither mutates inputs nor invalidates the
                # retrieved value, so the example's repeated get remains visible.
                if (
                    isinstance(statement, nodes.If)
                    and isinstance(statement.test, nodes.Compare)
                    and isinstance(statement.test.left, nodes.Name)
                    and statement.test.left.name in read_results
                    and len(statement.test.ops) == 1
                    and statement.test.ops[0][0] == "is"
                    and isinstance(statement.test.ops[0][1], nodes.Const)
                    and statement.test.ops[0][1].value is None
                    and not statement.orelse
                    and len(statement.body) == 1
                    and isinstance(statement.body[0], nodes.Raise)
                ):
                    finish_sequence()
                    continue
                call = body_call(statement)
                if call is not None and is_read(project, call) and simple_read(call):
                    key = call.as_string()
                    arguments = {item.name for item in call.nodes_of_class(nodes.Name)}
                    assigned = {
                        target.name
                        for target in getattr(statement, "targets", ())
                        if isinstance(target, nodes.AssignName)
                    }
                    if key in reads:
                        emit(
                            "FF-R6-001",
                            call,
                            "Potentially repeated database retrieval in the same straight-line operation.",
                            [
                                f"Earlier read at line {reads[key].lineno}: {key}",
                                "No intervening unknown call, mutation or control-flow boundary.",
                            ],
                            "Reuse the earlier result if snapshot and freshness requirements permit it.",
                        )
                    # Assigning a call's own input changes the next read's key.
                    if not assigned & arguments:
                        reads[key] = call
                    if assigned:
                        reads = {
                            key: previous
                            for key, previous in reads.items()
                            if not any(
                                item.name in assigned
                                for item in previous.nodes_of_class(nodes.Name)
                            )
                        }
                    read_results.update(assigned)
                    # Query consolidation needs equivalent stable inputs and
                    # no dependency on previous query results.
                    signature = tuple(arg.as_string() for arg in call.args)
                    if (
                        sequence
                        and tuple(arg.as_string() for arg in sequence[0].args)
                        != signature
                    ):
                        finish_sequence()
                    if all(previous.as_string() != key for previous in sequence):
                        sequence.append(call)
                    continue
                finish_sequence()
                reads.clear()
                read_results.clear()
                # Visit separate blocks independently, never merge branch state.
                for field in ("body", "orelse", "finalbody"):
                    child = getattr(statement, field, None)
                    if child and not isinstance(statement, (*FUNCTION, nodes.ClassDef)):
                        scan_block(child)
                for handler in getattr(statement, "handlers", ()):
                    scan_block(handler.body)
            finish_sequence()

        scan_block(function.body)

        # R7: round trips involving two Pydantic models require investigation;
        # direct conversion from a different representation is legitimate.
        for call in calls:
            target = project.resolve(call.func)
            is_model_constructor = project.is_model(target)
            is_validation = (
                isinstance(call.func, nodes.Attribute)
                and call.func.attrname == "model_validate"
                and project.is_model(project.resolve(call.func.expr))
            )
            values = (
                [*call.args, *(kw.value for kw in call.keywords)]
                if is_model_constructor or is_validation
                else []
            )
            for value in values:
                if (
                    isinstance(value, nodes.Call)
                    and isinstance(value.func, nodes.Attribute)
                    and value.func.attrname == "model_dump"
                    and not value.args
                    and not value.keywords
                ):
                    receiver = value.func.expr
                    model = ""
                    if isinstance(receiver, nodes.Name):
                        _, definitions = receiver.lookup(receiver.name)
                        if len(definitions) == 1 and isinstance(
                            definitions[0], nodes.AssignName
                        ):
                            assignment = definitions[0].parent
                            constructed = body_call(assignment)
                            if constructed:
                                model = project.resolve(constructed.func)
                                if (
                                    isinstance(constructed.func, nodes.Attribute)
                                    and constructed.func.attrname == "model_validate"
                                ):
                                    model = project.resolve(constructed.func.expr)
                    if project.is_model(model) and not project.has_custom_validation(
                        model
                    ):
                        emit(
                            "FF-R7-001",
                            call,
                            "Potentially unnecessary model-to-dictionary-to-model round trip.",
                            [f"Intermediate model: {model}", call.as_string()],
                            "Construct the required result directly if the intermediate schema adds no validation or transformation.",
                        )

    execution = project.execution()
    findings.extend(analyse_semantics(project, execution))
    findings.extend(analyse_path_parameters(project, execution))
    findings.extend(analyse_route_validation(project, execution))
    construction_contexts = {}
    for edge in execution.edges:
        if edge.kind in {"call", "await"}:
            construction_contexts.setdefault(
                (edge.source.path, edge.source.line), []
            ).append(edge)
    findings = [
        finding
        for finding in findings
        if not (
            finding.rule == "FF-R2-001"
            and construction_contexts.get((finding.path, finding.line))
            and all(
                edge.lifetime == "application" and edge.phase in {"startup", "lifespan"}
                for edge in construction_contexts[(finding.path, finding.line)]
            )
        )
    ]
    proven_retention = {
        (finding.path, finding.line)
        for finding in findings
        if finding.rule == "FF-R2-003"
    }
    findings = [
        finding
        for finding in findings
        if finding.rule != "FF-R2-002"
        or (finding.path, finding.line) not in proven_retention
    ]
    return ordered(
        list(
            {
                (finding.line, finding.column, *finding.identity()): finding
                for finding in findings
            }.values()
        )
    )
