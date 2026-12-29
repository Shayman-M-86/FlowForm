"""FlowForm's application model: how the real app is composed and entered.

Discovers execution entry points from the actual application factory -- router
composition, authentication middleware, permission guards, dependency
providers, lifespans and worker runners -- and seeds request facts
(authenticated identity, authorization, validated bodies). FlowForm's own
configuration classes are modeled here too. Rule policy lives in checks.
"""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.semantic import contracts
from flowcheck.semantic.calls import CALLS
from flowcheck.semantic.model import (
    UNKNOWN,
    Authorization,
    Context,
    Edge,
    Entry,
    EventKind,
    Frame,
)
from flowcheck.syntax import annotation_of, parameters, path_slots

# FlowForm configuration classes -------------------------------------------------


@CALLS.symbol(a.SETTINGS)
def settings(call):
    return call.fresh(call.symbol, "settings", lifetime="application", fields=call.kwargs)


@CALLS.method("get_secret_value", "__str__", kinds={"settings", "configuration"})
def secret(call, receiver, facts, method):
    return receiver


@CALLS.symbol(a.DATABASE_CONFIG)
def database_config(call):
    return call.object("database_config")


@CALLS.method("get_engine", "create_session_maker", kinds={"database_config"})
def database_factory(call, receiver, facts, method):
    fields = call.fields(receiver)
    if method not in fields:
        fields[method] = call.fresh(
            kind="engine" if method == "get_engine" else "session_factory",
            lifetime="application",
            fields={"database": fields.get("bind_key", UNKNOWN)},
        )
    return fields[method]


# Application topology ------------------------------------------------------------


class FlowFormApplication:
    def __init__(self, execution):
        self.e = execution
        self.project = execution.project

    def fields(self, value, state):
        return self.e.fields(value, state)

    def symbol(self, value, state):
        return self.e.symbol(value, state)

    def contract(self, symbols, node):
        valid = True
        for symbol in symbols:
            if not contracts.reviewed(self.project, symbol):
                self.e.note(
                    node,
                    symbol,
                    "Reviewed security postcondition changed or is absent; guarantee withheld",
                )
                valid = False
        return valid

    def entry(self, symbol, kind, lifetime, phase, node, path="", guarantees=()):
        node = self.project.functions.get(symbol, node)
        self.e.graph.entries.append(Entry(symbol, kind, lifetime, phase, self.e.source(node), path, guarantees))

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
                    **{key: val for key, val in fields.items() if not key.startswith("arg")},
                    **kwargs,
                },
                state,
                frame,
                node,
            )
        return self.e.call(value, [], kwargs, node, state, frame)

    def build(self):
        name = a.APP_FACTORY
        function = self.project.functions.get(name)
        if function is None:
            return
        context = Context(name, "application", "startup")
        frame = Frame(name, function, {}, context)
        self.entry(name, "application", "application", "startup", function)
        app = self.e.invoke(name, [], {}, self.e.base, frame, function)
        options = self.fields(app, self.e.base)
        if self.symbol(app, self.e.base) != v.LITESTAR_APP:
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
                v.LITESTAR_STATE,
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
            if self.symbol(plugin, self.e.base) != v.SQLALCHEMY_PLUGIN:
                continue
            for config in self.e.contents(self.fields(plugin, self.e.base).get("config", UNKNOWN), self.e.base):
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

    def mount(self, value, prefix, inherited, guards, opt, app_options, app, startup, seen):
        state = self.e.base
        if value.refs:
            if value.refs & seen:
                self.e.note(startup.node, "router", "Cyclic router configuration")
                return
            fields = self.fields(value, state)
            if self.symbol(value, state) == v.LITESTAR_ROUTER:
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
                for handler in self.e.contents(fields.get("route_handlers", UNKNOWN), state):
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
            if not isinstance(decorator, nodes.Call) or self.project.resolve(decorator.func) not in v.HTTP_DECORATORS:
                continue
            fields = {keyword.arg: self.e.eval(keyword.value, state, startup) for keyword in decorator.keywords if keyword.arg}
            path = self.e.eval(decorator.args[0], state, startup) if decorator.args else fields.get("path", self.e.constant(""))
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

    def authenticate(self, function, method, path, opt, options, connection, state, frame):
        """Seed a verified identity when the reviewed middleware applies."""
        authenticated = False
        if method == "route":
            self.e.note(
                function,
                "route",
                "Multi-method route authentication policy is unresolved",
            )
        bypass = method in {"options", "route"} or path == a.SCHEMA_PATH or path.startswith(a.SCHEMA_PATH + "/")
        if bypass or any(opt.get(key, UNKNOWN).known and opt[key].constant for key in ("exclude_from_auth", "optional_auth")):
            return False
        for middleware in self.e.contents(options.get("middleware", UNKNOWN), state):
            middleware_fields = self.fields(middleware, state)
            target = middleware_fields.get("arg0", UNKNOWN)
            if any(key in opt and not opt[key].known for key in ("exclude_from_auth", "optional_auth")) or (
                "exclude" in middleware_fields and middleware_fields["exclude"].constant != a.AUTH_EXCLUSION
            ):
                self.e.note(
                    function,
                    target.symbol,
                    "Authentication exclusion is unresolved; identity guarantee withheld",
                )
                continue
            if target.symbol == a.AUTH and self.contract(contracts.AUTHENTICATION, function):
                evidence = (
                    f"Registered authentication middleware {a.AUTH}",
                    "Successful middleware validates signature/issuer/audience/expiry and a nonempty string sub",
                    "A user token yields the UUID user claim; a client-credentials token yields no user",
                )
                identity = self.e.fresh(state, function, frame, "uuid.UUID", "identity", proof=evidence)
                self.fields(connection, state)["user"] = identity
                self.fields(connection, state)["auth"] = self.e.fresh(
                    state,
                    function,
                    frame,
                    "jwt.claims",
                    "dict",
                    fields={"sub": self.e.fresh(state, function, frame, "str", "data", proof=evidence)},
                    proof=evidence,
                )
                self.entry(
                    f"{a.AUTH}.authenticate_request",
                    frame.context.name,
                    "request",
                    "authentication",
                    function,
                    path,
                    ("verified JWT claims", "nonempty subject", "user UUID or machine client"),
                )
                authenticated = True
            else:
                self.e.note(
                    function,
                    target.symbol,
                    "Middleware effects have no reviewed identity model",
                )
                authenticated = False
        return authenticated

    def authorize(
        self,
        function,
        path,
        guards,
        opt,
        app,
        connection,
        path_params,
        request_state,
        authenticated,
        state,
        frame,
    ):
        """Attach a grant to the request when the reviewed guard applies."""
        authorized = False
        for guard in guards:
            guard_type = self.symbol(guard, state)
            if guard_type == a.USER_GUARD_ENTRY:
                if authenticated and self.contract(contracts.USER_GUARD, function):
                    self.entry(a.USER_GUARD_ENTRY, frame.context.name, "request", "authorization", function, path, ("user identity",))
                continue
            if guard_type == a.MACHINE_GUARD_ENTRY:
                authorized = self.authorize_machine(function, path, opt, app, authenticated, state, frame) or authorized
                continue
            if guard_type == a.GUARD_ENTRY:
                if not self.contract(contracts.GUARD_DELEGATE, function):
                    continue
                guard = self.fields(self.fields(app, state).get("state", UNKNOWN), state).get(a.PERMISSION_GUARD_STATE, UNKNOWN)
                guard_type = self.symbol(guard, state)
                if guard_type != a.GUARD:
                    self.e.note(
                        function,
                        a.GUARD_ENTRY,
                        f"Application state {a.PERMISSION_GUARD_STATE} does not resolve to the configured PermissionGuard",
                    )
                    continue
                self.entry(
                    a.GUARD_ENTRY,
                    frame.context.name,
                    "request",
                    "authorization",
                    function,
                    path,
                )
            if guard_type != a.GUARD:
                self.e.note(function, guard_type, "Guard postconditions are unresolved")
                self.e.invalidate([connection], state)
                continue
            permission = opt.get("permission", UNKNOWN)
            if not (authenticated and permission.known and self.contract(contracts.GUARD, function)):
                self.e.note(
                    function,
                    a.GUARD,
                    "Authorization requires a modeled identity, permission and reviewed guard contract",
                )
                continue
            # A project-scoped survey operation explicitly overrides the permission prefix.
            resource = opt["resource"].constant if "resource" in opt else str(permission.constant).partition(":")[0]
            if resource not in {"project", "survey"}:
                self.e.note(function, a.GUARD, "Guard resource is unresolved")
                continue
            subject = self.fields(connection, state).get("user", UNKNOWN)
            params = self.fields(path_params, state)
            project_parameter, survey_parameter = a.GUARD_RESOURCE_PARAMETERS
            project = params.get(project_parameter, UNKNOWN)
            survey = params.get(survey_parameter, UNKNOWN) if resource == "survey" else self.e.constant(None)
            if project == UNKNOWN or survey == UNKNOWN:
                self.e.note(function, a.GUARD, "Guard resource parameters are unresolved")
                continue
            fresh = opt.get("fresh", UNKNOWN).constant is True
            proof = (
                *self.e.facts(subject, state).proof,
                f"{a.GUARD} authorizes {permission.constant} on this {resource}",
                "Fresh database grant required" if fresh else "Guard's cached-grant freshness policy applies",
            )
            grant = self.e.fresh(
                state,
                function,
                frame,
                a.GRANT,
                "authorization",
                proof=proof,
                fields={
                    "user_id": subject,
                    "project_id": project,
                    "survey_id": survey,
                },
            )
            for ref in grant.refs:
                state.heap[ref].authorization = Authorization(subject, project, survey, str(permission.constant), fresh, proof)
            self.fields(request_state, state)["permission"] = grant
            self.entry(
                f"{a.GUARD}.__call__",
                frame.context.name,
                "request",
                "authorization",
                function,
                path,
                (str(permission.constant), resource),
            )
            authorized = True
        return authorized

    def authorize_machine(self, function, path, opt, app, authenticated, state, frame):
        """Admit only the configured machine client with the route's scope."""
        if not self.contract(contracts.MACHINE_GUARD_DELEGATE, function):
            return False
        guard = self.fields(self.fields(app, state).get("state", UNKNOWN), state).get(a.MACHINE_GUARD_STATE, UNKNOWN)
        if self.symbol(guard, state) != a.MACHINE_GUARD:
            self.e.note(
                function,
                a.MACHINE_GUARD_ENTRY,
                f"Application state {a.MACHINE_GUARD_STATE} does not resolve to the configured MachineClientGuard",
            )
            return False
        scope = opt.get("scope", UNKNOWN)
        if not (authenticated and scope.known and self.contract(contracts.MACHINE_GUARD, function)):
            self.e.note(
                function,
                a.MACHINE_GUARD,
                "Machine-client authorization requires a modeled identity, a declared scope and a reviewed guard contract",
            )
            return False
        self.entry(
            a.MACHINE_GUARD_ENTRY,
            frame.context.name,
            "request",
            "authorization",
            function,
            path,
            ("configured machine client", f"scope {scope.constant}"),
        )
        return True

    def request(self, function, path, providers, guards, opt, options, app, method):
        state = self.e.base.copy()
        context = Context(f"request:{method}:{path}:{function.qname()}", "request", "request")
        frame = Frame(function.qname(), function, {}, context)
        request_state = self.e.fresh(state, function, frame, kind="request_state")
        path_params = self.e.fresh(state, function, frame, kind="dict")
        for name, kind in path_slots(path).items():
            self.fields(path_params, state)[name] = self.e.fresh(state, function, frame, kind or "str", "path_parameter")
        connection = self.e.fresh(
            state,
            function,
            frame,
            v.LITESTAR_REQUEST,
            "connection",
            fields={"state": request_state, "path_params": path_params, "app": app},
        )
        authenticated = self.authenticate(function, method, path, opt, options, connection, state, frame)
        authorized = self.authorize(
            function,
            path,
            guards,
            opt,
            app,
            connection,
            path_params,
            request_state,
            authenticated,
            state,
            frame,
        )
        self.e.record(
            EventKind.ROUTE_SECURITY,
            path,
            guards,
            function,
            state,
            frame,
            detail="declares permission" if "permission" in opt else "",
        )
        env = {"request": connection, "connection": connection, "state": request_state}
        frame.env = env
        for argument, _ in parameters(function):
            name = argument.name
            if name in env:
                continue
            if name in self.fields(path_params, state):
                env[name] = self.fields(path_params, state)[name]
            elif name in providers:
                env[name] = self.provider(name, providers, state, frame, app, set())
            elif name == "data":
                model = self.project.resolve(annotation_of(function, name))
                if self.project.is_model(model):
                    env[name] = self.e.fresh(
                        state,
                        function,
                        frame,
                        model,
                        "model",
                        validated=frozenset({model}),
                        proof=(f"Litestar validates request body at {self.e.source(function).describe()}",),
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
                proof=(f"Advanced Alchemy {name}; database={fields.get('database', UNKNOWN).constant}",),
                fields={"database": fields.get("database", UNKNOWN)},
            )
        elif self.symbol(target := fields.get("target", registration), state) == "app.database.native.NativeDatabase.provide" and name in {
            "core_conn",
            "response_conn",
        }:
            value = self.e.fresh(
                state,
                frame.node,
                frame,
                "asyncpg.Connection",
                "session",
                lifetime="request",
                fields={"database": self.e.constant(name.removesuffix("_conn"))},
            )
        elif "thunk" in self.e.facts(target, state).kinds:
            # Provide(lambda: surveys): the instance built at startup, as is.
            value = self.fields(target, state).get("value", UNKNOWN)
        else:
            function = self.project.functions.get(target.symbol)
            if not function:
                self.e.note(frame.node, target.symbol, "Dependency provider is unresolved")
                return UNKNOWN
            self.entry(target.symbol, frame.context.name, "request", "dependency", function)
            kwargs = {}
            for argument, _ in parameters(function):
                if argument.name in providers:
                    kwargs[argument.name] = self.provider(argument.name, providers, state, frame, app, resolving | {name})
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
                    v.LITESTAR_PROVIDE,
                    "provider_cache",
                    lifetime="application",
                )
                self.fields(owner, state)["value"] = value
                self.e.retention(
                    owner,
                    value,
                    function,
                    state,
                    frame,
                    kind=EventKind.CACHED_REQUEST,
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
        """Record a core grant lookup, with any authorization it re-derives."""
        if symbol != a.GET_GRANT:
            return
        parameters = a.GET_GRANT_PARAMETERS
        values = {
            name: args[index] if index < len(args) else kwargs.get(name, self.e.constant(None) if name == "survey_id" else UNKNOWN)
            for index, name in enumerate(parameters)
        }
        if self.e.facts(values["conn"], state).databases != (a.CORE_DATABASE,):
            return
        established = ""
        for ref in sorted(self.e.reachable(frame.env.values(), state)):
            authorization = state.heap[ref].authorization
            if (
                authorization
                and all(values[name] != UNKNOWN for name in parameters[1:])
                and (
                    values["user_id"] == authorization.subject
                    and values["project_id"] == authorization.project
                    and values["survey_id"] == authorization.survey
                )
            ):
                established = "; ".join(authorization.evidence)
                break
        self.e.record(
            EventKind.PERMISSION_LOOKUP,
            symbol,
            args,
            node,
            state,
            frame,
            detail=established,
        )

    def workers(self):
        for name, tree in sorted(self.project.modules.items()):
            if not a.below(name, a.WORKERS):
                continue
            for node in tree.body:
                if isinstance(node, nodes.If) and node.test.as_string() in {
                    "__name__ == '__main__'",
                    '__name__ == "__main__"',
                }:
                    frame = Frame(name, tree, {}, Context(name, "job", "worker"))
                    self.entry(name, name, "job", "worker", node)
                    self.e.block(node.body, self.e.base.copy(), frame)
