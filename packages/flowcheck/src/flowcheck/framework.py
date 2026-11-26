"""FlowForm's concrete Litestar, database, authentication and lifecycle models."""

from hashlib import sha256

from astroid import nodes

from flowcheck.semantic_model import (
    UNKNOWN,
    Authorization,
    Context,
    Edge,
    Entry,
    Frame,
)

AUTH = "app.api.middleware.authentication.Auth0AuthenticationMiddleware"
GUARD = "app.api.guards.permissions.guard.PermissionGuard"
GUARD_ENTRY = "app.api.guards.permissions.guard.require_permission"
GRANT = "app.api.guards.permissions.tokens.Grant"
HTTP_DECORATORS = {
    f"litestar.{name}"
    for name in ("get", "post", "put", "patch", "delete", "route", "head", "options")
}

# These are reviewed postcondition models, not recognition by class name. A
# changed implementation loses the modeled guarantees until its contract is
# reviewed. Astroid normalization excludes comments and formatting differences.
SECURITY_CONTRACTS = {
    GUARD_ENTRY: "1601e715b3d4dda83a0002878e26e7be2d026196c7e6ab3fc2f6f2829a7dd9df",
    f"{AUTH}.__init__": "08db4f425c5186f6e645b9ab580e5313e7370db48cc0f85b2ea2a1bb7e964299",
    f"{AUTH}.authenticate_request": "dbce475b0874439b8d083f9f3a2c4543947cc6563d4b8fdde7ed003efb762324",
    "app.integrations.auth0.auth0.create_auth0_client": "55a6f63ee2c4b1a010dd50abe4d14702dfac8f06bee2a2df11563eae8b666bc4",
    f"{GUARD}.__init__": "5fdd0b3a96cbd5970edeed466986414a0e274189950817510ea38bf9727afdf1",
    f"{GUARD}.__call__": "8dbf425495aaee375b75071552a07d6b9df78a4b4f8f86dc43f6de8edd260d42",
    "app.api.guards.permissions.tokens.read": "d35ee1b0871b84623a08ec750f3e097b605efda514c36cc863ef399ded98d5bf",
    f"{GRANT}.applies_to": "0f545ad3633e3140c78752239c52ef0fbfc4db7c16a9609bca7a6e839706a091",
    "app.api.guards.permissions.repository.get_grant": "7e97614e384807d28b31a9533474534e849893464fff1d080ba73912285e1b01",
}

# Third-party calls with no effect on application objects. Treating them as
# unresolved would only discard facts and add coverage noise.
PURE_CALLS = {"sqlalchemy.text", "sqlalchemy.select"}
LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}


def fingerprint(function) -> str:
    return sha256(function.as_string().encode()).hexdigest()


def contract_status(project) -> list[dict]:
    """Compare reviewed security models with the current implementation."""
    rows = []
    for symbol, expected in SECURITY_CONTRACTS.items():
        function = project.functions.get(symbol)
        current = fingerprint(function) if function else None
        rows.append(
            {
                "symbol": symbol,
                "status": "reviewed"
                if current == expected
                else "missing"
                if current is None
                else "changed",
                "reviewed": expected,
                "current": current,
            }
        )
    return rows


class Framework:
    def __init__(self, execution):
        self.e = execution
        self.project = execution.project

    def fields(self, value, state):
        if len(value.refs) == 1:
            return state.heap[next(iter(value.refs))].fields
        return {}

    def symbol(self, value, state):
        return value.symbol or next(iter(self.e.facts(value, state).types), "")

    def object(self, symbol, kind, args, kwargs, node, state, frame):
        return self.e.fresh(
            state,
            node,
            frame,
            symbol,
            kind,
            fields={
                **{f"arg{index}": value for index, value in enumerate(args)},
                **kwargs,
            },
        )

    def call(self, target, args, kwargs, node, state, frame):
        symbol = target.symbol
        if symbol == "logging.getLogger":
            return self.e.fresh(
                state, node, frame, "logging.Logger", "logger", lifetime="application"
            )
        if symbol in PURE_CALLS:
            return UNKNOWN
        if symbol == "functools.partial":
            return self.object(symbol, "partial", args, kwargs, node, state, frame)
        if symbol == "litestar.di.Provide":
            fields = {
                "target": args[0] if args else kwargs.get("dependency", UNKNOWN),
                "use_cache": kwargs.get(
                    "use_cache", args[1] if len(args) > 1 else self.e.constant(False)
                ),
            }
            return self.e.fresh(
                state,
                node,
                frame,
                symbol,
                "provider",
                lifetime="application",
                fields=fields,
            )
        if symbol in {
            "litestar.Litestar",
            "litestar.Router",
            "litestar.middleware.DefineMiddleware",
            "advanced_alchemy.extensions.litestar.SQLAlchemyPlugin",
        }:
            return self.object(symbol, "framework", args, kwargs, node, state, frame)
        if symbol == "litestar.datastructures.State":
            return self.e.fresh(
                state,
                node,
                frame,
                symbol,
                "state",
                fields=self.e.mapping(args[0], state) if args else {},
            )
        if symbol == "app.core.settings.Settings":
            return self.e.fresh(
                state,
                node,
                frame,
                symbol,
                "settings",
                lifetime="application",
                fields=kwargs,
            )
        if symbol == "app.database.config.DatabaseConfig":
            return self.object(
                symbol, "database_config", args, kwargs, node, state, frame
            )
        if symbol in {
            "httpx.AsyncClient",
            "httpx.Client",
            "flowform_cache.SharedKeyCache",
        }:
            if frame.context.lifetime in {"request", "job"}:
                self.e.record("construction", symbol, args, node, state, frame)
            if (
                symbol == "flowform_cache.SharedKeyCache"
                and frame.context.phase != "lifespan"
                and frame.context.lifetime != "unknown"
            ):
                self.e.record("fork_resource", symbol, args, node, state, frame)
            return self.object(symbol, "client", args, kwargs, node, state, frame)
        if symbol.startswith(
            (
                "litestar.openapi.",
                "litestar.config.cors.",
                "litestar.logging.config.",
                "advanced_alchemy.config.",
                "advanced_alchemy.extensions.litestar.EngineConfig",
            )
        ):
            return self.object(
                symbol, "configuration", args, kwargs, node, state, frame
            )
        if symbol in {
            "sqlalchemy.ext.asyncio.AsyncSession",
            "sqlalchemy.ext.asyncio.session.AsyncSession",
        }:
            return self.e.fresh(
                state,
                node,
                frame,
                symbol,
                "session",
                lifetime="unit"
                if frame.context.lifetime == "application"
                else frame.context.lifetime,
            )
        if symbol in {
            "sqlalchemy.ext.asyncio.async_sessionmaker",
            "sqlalchemy.ext.asyncio.create_async_engine",
            "sqlalchemy.create_engine",
        }:
            if frame.context.lifetime in {"request", "job"}:
                self.e.record("construction", symbol, args, node, state, frame)
            return self.object(
                symbol,
                "session_factory"
                if symbol.endswith("async_sessionmaker")
                else "engine",
                args,
                kwargs,
                node,
                state,
                frame,
            )
        if target.receiver:
            receiver = target.receiver
            facts = self.e.facts(receiver, state)
            method = symbol.rsplit(".", 1)[-1]
            fields = self.fields(receiver, state)
            if "logger" in facts.kinds and method in LOG_METHODS:
                return self.e.constant(None)
            if "database_config" in facts.kinds and method in {
                "get_engine",
                "create_session_maker",
            }:
                if method not in fields:
                    fields[method] = self.e.fresh(
                        state,
                        node,
                        frame,
                        kind="engine" if method == "get_engine" else "session_factory",
                        lifetime="application",
                        fields={"database": fields.get("bind_key", UNKNOWN)},
                    )
                return fields[method]
            if "settings" in facts.kinds or "configuration" in facts.kinds:
                if method in {"get_secret_value", "__str__"}:
                    return receiver
            if "dict" in facts.kinds and method == "get":
                key = args[1] if len(args) > 1 else UNKNOWN
                if key.known:
                    return fields.get(
                        str(key.constant),
                        args[2] if len(args) > 2 else self.e.constant(None),
                    )
            if "list" in facts.kinds and method in {"append", "extend"}:
                values = (
                    args[1:]
                    if method == "append"
                    else self.e.contents(args[1], state)
                    if len(args) > 1
                    else []
                )
                for value in values:
                    fields[str(len(fields))] = value
                    self.e.retention(receiver, value, node, state, frame)
                return self.e.constant(None)
            if "session" in facts.kinds and method in {
                "execute",
                "scalar",
                "scalars",
                "get",
                "flush",
                "commit",
                "rollback",
                "refresh",
                "begin",
                "close",
            }:
                self.e.record("database", symbol, args, node, state, frame)
                if method in {
                    "flush",
                    "commit",
                    "rollback",
                    "refresh",
                    "begin",
                    "close",
                }:
                    state.reads.clear()
                    for obj in state.heap.values():
                        obj.authorization = None
                if method == "close":
                    for ref in receiver.refs:
                        state.heap[ref].closed = True
                return (
                    self.e.fresh(
                        state,
                        node,
                        frame,
                        kind="transaction",
                        fields={"session": receiver},
                    )
                    if method == "begin"
                    else UNKNOWN
                )
            if method == "model_dump" and any(
                self.project.is_model(name) for name in facts.types
            ):
                self.e.record(
                    "dump",
                    symbol,
                    [receiver],
                    node,
                    state,
                    frame,
                    detail="options" if kwargs or len(args) > 1 else "",
                )
                result = self.e.fresh(state, node, frame, kind="dict")
                for ref in result.refs:
                    state.heap[ref].proof = (*facts.proof, "model_dump")
                return result
        if target.refs and not target.symbol:
            facts = self.e.facts(target, state)
            if "session_factory" in facts.kinds:
                return self.e.fresh(
                    state,
                    node,
                    frame,
                    "sqlalchemy.ext.asyncio.AsyncSession",
                    "session",
                    lifetime="unit"
                    if frame.context.lifetime == "application"
                    else frame.context.lifetime,
                    fields={
                        "database": self.fields(target, state).get("database", UNKNOWN)
                    },
                )
            if "partial" in facts.kinds:
                fields = self.fields(target, state)
                return self.e.call(
                    fields.get("arg0", UNKNOWN),
                    args,
                    {
                        **{
                            key: value
                            for key, value in fields.items()
                            if not key.startswith("arg")
                        },
                        **kwargs,
                    },
                    node,
                    state,
                    frame,
                )
        if symbol == "asyncio.run" and len(args) == 1:
            return args[0]
        return None

    def contract(self, symbols, node):
        valid = True
        for symbol in symbols:
            function = self.project.functions.get(symbol)
            if function is None or fingerprint(function) != SECURITY_CONTRACTS.get(
                symbol
            ):
                self.e.note(
                    node,
                    symbol,
                    "Reviewed security postcondition changed or is absent; guarantee withheld",
                )
                valid = False
        return valid

    def entry(self, symbol, kind, lifetime, phase, node, path="", guarantees=()):
        node = self.project.functions.get(symbol, node)
        self.e.graph.entries.append(
            Entry(symbol, kind, lifetime, phase, self.e.source(node), path, guarantees)
        )

    def invoke_callable(self, value, kwargs, state, frame, node):
        if value.symbol in self.project.functions:
            return self.e.invoke(
                value.symbol,
                [value.receiver] if value.receiver else [],
                kwargs,
                state,
                frame,
                node,
            )
        if "partial" in self.e.facts(value, state).kinds:
            fields = self.fields(value, state)
            return self.invoke_callable(
                fields.get("arg0", UNKNOWN),
                {
                    **{
                        key: val
                        for key, val in fields.items()
                        if not key.startswith("arg")
                    },
                    **kwargs,
                },
                state,
                frame,
                node,
            )
        return self.e.call(value, [], kwargs, node, state, frame)

    def build(self):
        name = "app.core.app.create_app"
        function = self.project.functions.get(name)
        if function is None:
            return
        context = Context(name, "application", "startup")
        frame = Frame(name, function, {}, context)
        self.entry(name, "application", "application", "startup", function)
        app = self.e.invoke(name, [], {}, self.e.base, frame, function)
        options = self.fields(app, self.e.base)
        if self.symbol(app, self.e.base) != "litestar.Litestar":
            self.e.note(
                function,
                name,
                "Application factory did not resolve to a Litestar configuration",
            )
            return
        app_state = options.get("state", UNKNOWN)
        if app_state == UNKNOWN:
            app_state = self.e.fresh(
                self.e.base,
                function,
                frame,
                "litestar.datastructures.State",
                "state",
                lifetime="application",
            )
        options["state"] = app_state
        for hook in self.e.contents(options.get("lifespan", UNKNOWN), self.e.base):
            target = self.fields(hook, self.e.base).get("arg0", hook)
            self.entry(target.symbol, "lifespan", "application", "lifespan", function)
            lifespan = Frame(
                target.symbol,
                function,
                {},
                Context(target.symbol, "application", "lifespan"),
            )
            self.invoke_callable(hook, {"app": app}, self.e.base, lifespan, function)
        providers = self.e.mapping(options.get("dependencies", UNKNOWN), self.e.base)
        for plugin in self.e.contents(options.get("plugins", UNKNOWN), self.e.base):
            if (
                self.symbol(plugin, self.e.base)
                != "advanced_alchemy.extensions.litestar.SQLAlchemyPlugin"
            ):
                continue
            for config in self.e.contents(
                self.fields(plugin, self.e.base).get("config", UNKNOWN), self.e.base
            ):
                fields = self.fields(config, self.e.base)
                for attribute, kind in (
                    ("session_dependency_key", "session"),
                    ("engine_dependency_key", "engine"),
                ):
                    key = fields.get(attribute, UNKNOWN)
                    if key.known:
                        providers[str(key.constant)] = self.e.fresh(
                            self.e.base,
                            function,
                            frame,
                            kind="native_provider",
                            lifetime="application",
                            fields={
                                "resource": self.e.constant(kind),
                                "database": fields.get("bind_key", UNKNOWN),
                            },
                        )
        handlers = options.get("route_handlers", options.get("arg0", UNKNOWN))
        for handler in self.e.contents(handlers, self.e.base):
            self.mount(handler, "", providers, [], {}, options, app, frame, set())
        self.workers()

    def mount(
        self, value, prefix, inherited, guards, opt, app_options, app, startup, seen
    ):
        state = self.e.base
        if value.refs:
            if value.refs & seen:
                self.e.note(startup.node, "router", "Cyclic router configuration")
                return
            fields = self.fields(value, state)
            if self.symbol(value, state) == "litestar.Router":
                path = fields.get("path", fields.get("arg0", self.e.constant("")))
                if not path.known:
                    self.e.note(startup.node, "router", "Router path is unresolved")
                providers = {
                    **inherited,
                    **self.e.mapping(fields.get("dependencies", UNKNOWN), state),
                }
                combined_opt = {
                    **opt,
                    **self.e.mapping(fields.get("opt", UNKNOWN), state),
                }
                combined_guards = [
                    *guards,
                    *self.e.contents(fields.get("guards", UNKNOWN), state),
                ]
                for handler in self.e.contents(
                    fields.get("route_handlers", UNKNOWN), state
                ):
                    self.mount(
                        handler,
                        prefix + str(path.constant or ""),
                        providers,
                        combined_guards,
                        combined_opt,
                        app_options,
                        app,
                        startup,
                        seen | value.refs,
                    )
                return
        function = self.project.functions.get(value.symbol)
        if function is None or function.decorators is None:
            self.e.note(
                startup.node,
                value.symbol,
                "Mounted handler or controller is unresolved",
            )
            return
        for decorator in function.decorators.nodes:
            if (
                not isinstance(decorator, nodes.Call)
                or self.project.resolve(decorator.func) not in HTTP_DECORATORS
            ):
                continue
            fields = {
                keyword.arg: self.e.eval(keyword.value, state, startup)
                for keyword in decorator.keywords
                if keyword.arg
            }
            path = (
                self.e.eval(decorator.args[0], state, startup)
                if decorator.args
                else fields.get("path", self.e.constant(""))
            )
            route_path = prefix + str(path.constant or "")
            providers = {
                **inherited,
                **self.e.mapping(fields.get("dependencies", UNKNOWN), state),
            }
            route_opt = {**opt, **self.e.mapping(fields.get("opt", UNKNOWN), state)}
            route_guards = [
                *guards,
                *self.e.contents(fields.get("guards", UNKNOWN), state),
            ]
            self.request(
                function,
                route_path,
                providers,
                route_guards,
                route_opt,
                app_options,
                app,
                self.project.resolve(decorator.func).rsplit(".", 1)[-1],
            )

    def request(self, function, path, providers, guards, opt, options, app, method):
        state = self.e.base.copy()
        context = Context(
            f"request:{method}:{path}:{function.qname()}", "request", "request"
        )
        frame = Frame(function.qname(), function, {}, context)
        request_state = self.e.fresh(state, function, frame, kind="request_state")
        path_params = self.e.fresh(state, function, frame, kind="dict")
        for name in ("project_id", "survey_id"):
            if "{" + name + ":" in path or "{" + name + "}" in path:
                self.fields(path_params, state)[name] = self.e.fresh(
                    state, function, frame, "int", "path_parameter"
                )
        connection = self.e.fresh(
            state,
            function,
            frame,
            "litestar.Request",
            "connection",
            fields={"state": request_state, "path_params": path_params, "app": app},
        )
        authenticated = False
        if method == "route":
            self.e.note(
                function,
                "route",
                "Multi-method route authentication policy is unresolved",
            )
        bypass = (
            method in {"options", "route"}
            or path == "/schema"
            or path.startswith("/schema/")
        )
        if not bypass and not (
            opt.get("exclude_from_auth", UNKNOWN).known
            and opt["exclude_from_auth"].constant
        ):
            for middleware in self.e.contents(
                options.get("middleware", UNKNOWN), state
            ):
                middleware_fields = self.fields(middleware, state)
                target = middleware_fields.get("arg0", UNKNOWN)
                if (
                    "exclude_from_auth" in opt and not opt["exclude_from_auth"].known
                ) or (
                    "exclude" in middleware_fields
                    and middleware_fields["exclude"].constant != r"^/schema(?:/|$)"
                ):
                    self.e.note(
                        function,
                        target.symbol,
                        "Authentication exclusion is unresolved; identity guarantee withheld",
                    )
                    continue
                if target.symbol == AUTH and self.contract(
                    [
                        f"{AUTH}.__init__",
                        f"{AUTH}.authenticate_request",
                        "app.integrations.auth0.auth0.create_auth0_client",
                    ],
                    function,
                ):
                    evidence = (
                        f"Registered authentication middleware {AUTH}",
                        "Successful middleware validates signature/issuer/audience/expiry and a nonempty string sub",
                    )
                    identity = self.e.fresh(
                        state, function, frame, "str", "identity", proof=evidence
                    )
                    self.fields(connection, state)["user"] = identity
                    self.fields(connection, state)["auth"] = self.e.fresh(
                        state,
                        function,
                        frame,
                        "jwt.claims",
                        "dict",
                        fields={"sub": identity},
                        proof=evidence,
                    )
                    self.entry(
                        f"{AUTH}.authenticate_request",
                        context.name,
                        "request",
                        "authentication",
                        function,
                        path,
                        ("verified JWT claims", "nonempty subject"),
                    )
                    authenticated = True
                else:
                    self.e.note(
                        function,
                        target.symbol,
                        "Middleware effects have no reviewed identity model",
                    )
                    authenticated = False
        authorized = False
        for guard in guards:
            guard_type = self.symbol(guard, state)
            if guard_type == GUARD_ENTRY:
                if not self.contract([GUARD_ENTRY], function):
                    continue
                guard = self.fields(
                    self.fields(app, state).get("state", UNKNOWN), state
                ).get("permission_guard", UNKNOWN)
                guard_type = self.symbol(guard, state)
                if guard_type != GUARD:
                    self.e.note(
                        function,
                        GUARD_ENTRY,
                        "Application state permission_guard does not resolve to the configured PermissionGuard",
                    )
                    continue
                self.entry(
                    GUARD_ENTRY,
                    context.name,
                    "request",
                    "authorization",
                    function,
                    path,
                )
            if guard_type != GUARD:
                self.e.note(function, guard_type, "Guard postconditions are unresolved")
                self.e.invalidate([connection], state)
                continue
            symbols = [
                f"{GUARD}.__init__",
                f"{GUARD}.__call__",
                "app.api.guards.permissions.tokens.read",
                f"{GRANT}.applies_to",
                "app.api.guards.permissions.repository.get_grant",
            ]
            permission, resource = (
                opt.get("permission", UNKNOWN),
                opt.get("resource", UNKNOWN),
            )
            if (
                authenticated
                and permission.known
                and resource.known
                and self.contract(symbols, function)
            ):
                subject = self.fields(connection, state).get("user", UNKNOWN)
                params = self.fields(path_params, state)
                project = params.get("project_id", UNKNOWN)
                survey = (
                    params.get("survey_id", UNKNOWN)
                    if resource.constant == "survey"
                    else self.e.constant(None)
                )
                if project == UNKNOWN or survey == UNKNOWN:
                    self.e.note(
                        function, GUARD, "Guard resource parameters are unresolved"
                    )
                    continue
                proof = (
                    *self.e.facts(subject, state).proof,
                    f"{GUARD} authorizes {permission.constant} on this {resource.constant}",
                    "Fresh database grant required"
                    if opt.get("fresh", UNKNOWN).constant is True
                    else "Guard's cached-grant freshness policy applies",
                )
                grant = self.e.fresh(
                    state,
                    function,
                    frame,
                    GRANT,
                    "authorization",
                    proof=proof,
                    fields={
                        "sub": subject,
                        "project_id": project,
                        "survey_id": survey,
                        "user_id": self.e.fresh(
                            state, function, frame, "int", "identity"
                        ),
                    },
                )
                for ref in grant.refs:
                    state.heap[ref].authorization = Authorization(
                        subject,
                        project,
                        survey,
                        str(permission.constant),
                        opt.get("fresh", UNKNOWN).constant is True,
                        proof,
                    )
                self.fields(request_state, state)["permission"] = grant
                self.entry(
                    f"{GUARD}.__call__",
                    context.name,
                    "request",
                    "authorization",
                    function,
                    path,
                    (str(permission.constant), str(resource.constant)),
                )
                authorized = True
            else:
                self.e.note(
                    function,
                    GUARD,
                    "Authorization requires a modeled identity, resource and reviewed guard contract",
                )
        if "permission" in opt and not guards:
            self.e.record(
                "missing_guard",
                GUARD,
                [],
                function,
                state,
                frame,
                detail="Route declares a permission but has no mounted guard",
            )
        env = {"request": connection, "connection": connection, "state": request_state}
        frame.env = env
        for argument in function.args.arguments:
            name = argument.name
            if name in env:
                continue
            if name in self.fields(path_params, state):
                env[name] = self.fields(path_params, state)[name]
            elif name in providers:
                env[name] = self.provider(name, providers, state, frame, app, set())
            elif name == "data":
                annotation = self.annotation(function, name)
                model = self.project.resolve(annotation)
                if self.project.is_model(model):
                    env[name] = self.e.fresh(
                        state,
                        function,
                        frame,
                        model,
                        "model",
                        validated=frozenset({model}),
                        proof=(
                            f"Litestar validates request body at {self.e.source(function).describe()}",
                        ),
                    )
        guarantees = tuple(
            item
            for item, exists in (
                ("authenticated identity", authenticated),
                ("resource authorization", authorized),
            )
            if exists
        )
        self.entry(
            function.qname(),
            context.name,
            "request",
            "handler",
            function,
            path,
            guarantees,
        )
        self.e.invoke(function.qname(), [], env, state, frame, function)

    @staticmethod
    def annotation(function, name):
        arguments = [
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        ]
        annotations = [
            *function.args.posonlyargs_annotations,
            *function.args.annotations,
            *function.args.kwonlyargs_annotations,
        ]
        return next(
            (
                annotation
                for argument, annotation in zip(arguments, annotations)
                if argument.name == name
            ),
            None,
        )

    def provider(self, name, providers, state, frame, app, resolving):
        if name in resolving:
            self.e.note(frame.node, name, "Dependency provider cycle")
            return UNKNOWN
        registration = providers[name]
        key = f"{frame.context.name}:{name}"
        if key in state.providers:
            return state.providers[key]
        fields = self.fields(registration, state)
        if "native_provider" in self.e.facts(registration, state).kinds:
            kind = str(fields.get("resource", UNKNOWN).constant)
            value = self.e.fresh(
                state,
                frame.node,
                frame,
                f"sqlalchemy.{kind}",
                kind,
                lifetime="request" if kind == "session" else "application",
                proof=(
                    f"Advanced Alchemy {name}; database={fields.get('database', UNKNOWN).constant}",
                ),
                fields={"database": fields.get("database", UNKNOWN)},
            )
        else:
            target = fields.get("target", registration)
            function = self.project.functions.get(target.symbol)
            if not function:
                self.e.note(
                    frame.node, target.symbol, "Dependency provider is unresolved"
                )
                return UNKNOWN
            self.entry(
                target.symbol, frame.context.name, "request", "dependency", function
            )
            kwargs = {}
            for argument in function.args.arguments:
                if argument.name in providers:
                    kwargs[argument.name] = self.provider(
                        argument.name, providers, state, frame, app, resolving | {name}
                    )
                elif argument.name == "state":
                    kwargs["state"] = self.fields(app, state).get("state", UNKNOWN)
                elif argument.name in {"request", "connection"}:
                    kwargs[argument.name] = frame.env.get(argument.name, UNKNOWN)
            value = self.invoke_callable(target, kwargs, state, frame, function)
            if fields.get("use_cache", UNKNOWN).constant is True:
                owner = self.e.fresh(
                    state,
                    function,
                    frame,
                    "litestar.di.Provide",
                    "provider_cache",
                    lifetime="application",
                )
                self.fields(owner, state)["value"] = value
                self.e.retention(
                    owner, value, function, state, frame, kind="cached_request"
                )
                for ref in value.refs:
                    obj = state.heap[ref]
                    if obj.kind not in {
                        "session",
                        "connection",
                        "identity",
                        "authorization",
                    }:
                        obj.lifetime = "application"
        state.providers[key] = value
        self.e.graph.edges.append(
            Edge(
                self.e.source(frame.node),
                self.symbol(registration, state),
                frame.context.name,
                "injection",
                ((name, self.e.facts(value, state)),),
                frame.trace,
                self.e.facts(value, state),
                lifetime=frame.context.lifetime,
                phase="dependency",
            )
        )
        return value

    def permission_lookup(self, symbol, args, kwargs, node, state, frame):
        if symbol != "app.api.guards.permissions.repository.get_grant":
            return
        parameters = ["session", "auth0_user_id", "project_id", "survey_id"]
        values = {
            name: args[index]
            if index < len(args)
            else kwargs.get(
                name, self.e.constant(None) if name == "survey_id" else UNKNOWN
            )
            for index, name in enumerate(parameters)
        }
        if self.e.facts(values["session"], state).databases != ("core",):
            return
        for ref in sorted(self.e.reachable(frame.env.values(), state)):
            authorization = state.heap[ref].authorization
            if (
                authorization
                and all(values[name] != UNKNOWN for name in parameters[1:])
                and (
                    values["auth0_user_id"] == authorization.subject
                    and values["project_id"] == authorization.project
                    and values["survey_id"] == authorization.survey
                )
            ):
                self.e.record(
                    "permission_lookup",
                    symbol,
                    args,
                    node,
                    state,
                    frame,
                    detail="; ".join(authorization.evidence),
                )
                break

    def workers(self):
        for name, tree in sorted(self.project.modules.items()):
            if not name.startswith("app.workers."):
                continue
            for node in tree.body:
                if isinstance(node, nodes.If) and node.test.as_string() in {
                    "__name__ == '__main__'",
                    '__name__ == "__main__"',
                }:
                    frame = Frame(name, tree, {}, Context(name, "job", "worker"))
                    self.entry(name, name, "job", "worker", node)
                    self.e.block(node.body, self.e.base.copy(), frame)
