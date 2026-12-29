"""Bounded symbolic execution of the ordinary patterns used by FlowForm.

This interprets Astroid nodes into semantic facts; it never executes Python from
the application. Library and framework calls are modeled by the registry in
calls.py (libraries.py, flowform.py); FlowForm's composition by flowform.py.
"""

from dataclasses import replace
from typing import TYPE_CHECKING

from astroid import nodes

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.semantic import libraries  # noqa: F401  (registers call models)
from flowcheck.semantic.calls import CALLS, Call
from flowcheck.semantic.flowform import FlowFormApplication
from flowcheck.semantic.model import (
    UNKNOWN,
    Context,
    Coverage,
    Edge,
    Event,
    EventKind,
    ExecutionGraph,
    Facts,
    Frame,
    Object,
    Outcome,
    Read,
    Source,
    State,
    Value,
)
from flowcheck.syntax import FUNCTION

if TYPE_CHECKING:
    from flowcheck.project import Project


class Execution:
    def __init__(self, project: Project):
        self.project = project
        self.graph = ExecutionGraph()
        self.serial = 0
        self.invocations = 0
        self.globals: dict[str, Value] = {}
        self.loading: set[str] = set()
        self.visited: set[str] = set()
        self.startup_types: set[str] = set()
        self.base = State()
        self.app = FlowFormApplication(self)

    def source(self, node) -> Source:
        module = node.root().name
        # Comprehensions have their own lexical scope, but no named frame.
        # Attribute coverage to the enclosing function/module instead.
        scope = node.frame()
        symbol = scope.qname() if hasattr(scope, "qname") else module
        return Source(
            self.project.paths[module],
            node.lineno or 1,
            symbol.removeprefix(module + "."),
        )

    def note(self, node, target: str, reason: str):
        item = Coverage(self.source(node), target, reason)
        if item not in self.graph.coverage:
            self.graph.coverage.append(item)

    def fresh(
        self,
        state,
        node,
        frame,
        type_name="",
        kind="data",
        lifetime=None,
        fields=None,
        validated=frozenset(),
        proof=(),
    ) -> Value:
        self.serial += 1
        reference = f"v{self.serial}"
        state.heap[reference] = Object(
            type_name,
            kind,
            lifetime or frame.context.lifetime,
            self.source(node),
            fields or {},
            validated,
            proof or frame.trace,
            owner="application" if (lifetime or frame.context.lifetime) == "application" else frame.context.name,
        )
        return Value(refs=frozenset({reference}))

    def facts(self, value: Value, state: State) -> Facts:
        objects = [state.heap[ref] for ref in sorted(value.refs) if ref in state.heap]
        if not objects:
            return Facts(types=(value.symbol,) if value.symbol else ())
        guaranteed = set(objects[0].validated)
        for obj in objects[1:]:
            guaranteed.intersection_update(obj.validated)
        return Facts(
            tuple(sorted({obj.type_name for obj in objects if obj.type_name})),
            tuple(sorted({obj.kind for obj in objects})),
            tuple(sorted({obj.lifetime for obj in objects})),
            tuple(sorted({obj.origin.describe() for obj in objects})),
            tuple(sorted(guaranteed)),
            tuple(dict.fromkeys(text for obj in objects for text in obj.proof)),
            any(obj.closed for obj in objects),
            tuple(sorted({obj.owner for obj in objects})),
            tuple(sorted(value.refs)),
            tuple(sorted({str(obj.fields["database"].constant) for obj in objects if obj.fields.get("database", UNKNOWN).known})),
            tuple(sorted({text for obj in objects if obj.authorization for text in obj.authorization.evidence}))
            if all(obj.authorization for obj in objects)
            else (),
        )

    def fields(self, value: Value, state: State) -> dict[str, Value]:
        """The live field map of a single-identity value, else a scratch dict."""
        if len(value.refs) == 1:
            return state.heap[next(iter(value.refs))].fields
        return {}

    def symbol(self, value: Value, state: State) -> str:
        return value.symbol or next(iter(self.facts(value, state).types), "")

    @staticmethod
    def constant(value) -> Value:
        return Value(constant=value, known=True)

    @staticmethod
    def combine(values: list[Value]) -> Value:
        if not values:
            return UNKNOWN
        first = values[0]
        if all(value == first for value in values):
            return first
        if all(value.refs for value in values):
            return Value(refs=frozenset().union(*(value.refs for value in values)))
        return UNKNOWN

    def contents(self, value, state) -> list[Value]:
        if len(value.refs) == 1:
            obj = state.heap.get(next(iter(value.refs)))
            if obj and obj.kind in {"list", "tuple"}:
                return [obj.fields[key] for key in sorted(obj.fields, key=int)]
        return []

    def mapping(self, value, state) -> dict[str, Value]:
        if len(value.refs) == 1:
            obj = state.heap.get(next(iter(value.refs)))
            if obj and obj.kind == "dict":
                return obj.fields.copy()
        return {}

    def reachable(self, values, state) -> set[str]:
        found, pending, seen = set(), list(values), set()
        while pending:
            value = pending.pop()
            if id(value) in seen:
                continue
            seen.add(id(value))
            if value.receiver:
                pending.append(value.receiver)
            pending.extend(item for _, item in value.captures)
            for ref in value.refs:
                if ref in found or ref not in state.heap:
                    continue
                found.add(ref)
                pending.extend(state.heap[ref].fields.values())
        return found

    def invalidate(self, values, state, *, reads=True):
        affected = self.reachable(values, state)
        affected |= {ref for ref in state.heap if self.reachable([Value(refs=frozenset({ref}))], state) & affected}
        for ref in affected:
            state.heap[ref].validated = frozenset()
            state.heap[ref].authorization = None
        if reads:
            state.reads.clear()

    def merge(self, outcomes, original):
        outcomes = [outcome for outcome in outcomes if not outcome.raised]
        if not outcomes:
            original.reads.clear()
            return UNKNOWN
        states = [outcome.state for outcome in outcomes]
        references = set().union(*(state.heap.keys() for state in states))
        heap = {}
        for ref in sorted(references):
            objects = [state.heap[ref] for state in states if ref in state.heap]
            obj = replace(objects[0], fields=objects[0].fields.copy())
            # A value present on only some paths is represented by a union of
            # reference identities. Existing identities must preserve facts on all paths.
            obj.validated = frozenset.intersection(*(item.validated for item in objects))
            obj.authorization = obj.authorization if all(item.authorization == obj.authorization for item in objects) else None
            obj.closed = any(item.closed for item in objects)
            obj.fields = {
                key: self.combine([item.fields.get(key, UNKNOWN) for item in objects])
                for key in sorted(set().union(*(item.fields.keys() for item in objects)))
            }
            heap[ref] = obj
        original.heap = heap
        original.reads = {key: record for key, record in states[0].reads.items() if all(state.reads.get(key) == record for state in states[1:])}
        original.providers = {
            key: value for key, value in states[0].providers.items() if all(state.providers.get(key) == value for state in states[1:])
        }
        return self.combine([outcome.value for outcome in outcomes])

    def global_value(self, symbol, state, frame):
        if symbol in self.project.functions or symbol in self.project.classes or symbol in self.project.modules:
            return Value(symbol=symbol)
        if symbol in self.globals and all(ref in state.heap for ref in self.globals[symbol].refs):
            return self.globals[symbol]
        module, _, name = symbol.rpartition(".")
        tree = self.project.modules.get(module)
        if tree is None or symbol in self.loading:
            return Value(symbol=symbol)
        definitions = tree.locals.get(name, ())
        if len(definitions) != 1:
            return Value(symbol=symbol)
        definition = definitions[0]
        if isinstance(definition, nodes.ImportFrom):
            return self.global_value(self.project.resolve_import(definition, name, frozenset()), state, frame)
        parent = definition.parent
        if not isinstance(parent, (nodes.Assign, nodes.AnnAssign)) or parent.value is None:
            return Value(symbol=symbol)
        self.loading.add(symbol)
        imported = Frame(
            module,
            tree,
            {},
            Context("module initialization", "application", "import"),
            frame.trace,
            frame.stack,
        )
        try:
            value = self.eval(parent.value, state, imported)
        finally:
            self.loading.remove(symbol)
        if frame.context.lifetime == "application":
            self.globals[symbol] = value
        return value

    @staticmethod
    def module_global(node) -> str:
        """Qualify a same-module global assigned from a computed value."""
        _, definitions = node.lookup(node.name)
        if len(definitions) == 1 and isinstance(definitions[0], nodes.AssignName):
            scope = definitions[0].scope()
            if isinstance(scope, nodes.Module):
                return f"{scope.name}.{node.name}"
        return ""

    def attribute(self, value, attr, state, frame, node):
        results = []
        for ref in value.refs:
            obj = state.heap.get(ref)
            if not obj:
                results.append(UNKNOWN)
                continue
            if attr in obj.fields:
                results.append(obj.fields[attr])
            elif (cls := self.project.classes.get(obj.type_name)) is not None and (
                len(definitions := cls.locals.get(attr, ())) == 1
                and isinstance(definitions[0], nodes.AssignName)
                and isinstance(definitions[0].parent, (nodes.Assign, nodes.AnnAssign))
                and isinstance(default := definitions[0].parent.value, nodes.Const)
            ):
                # Literal class metadata (e.g. FeatureService.dependency_key)
                # is read from the class, never invented as an instance field.
                results.append(self.eval(default, state, frame))
            elif f"{obj.type_name}.{attr}" in self.project.functions:
                function = self.project.functions[f"{obj.type_name}.{attr}"]
                decorators = function.decorators.nodes if function.decorators else []
                if any(self.project.resolve(decorator) in v.PROPERTY_DECORATORS for decorator in decorators):
                    results.append(
                        self.invoke(
                            function.qname(),
                            [Value(refs=frozenset({ref}))],
                            {},
                            state,
                            frame,
                            node,
                        )
                    )
                    continue
                results.append(
                    Value(
                        symbol=f"{obj.type_name}.{attr}",
                        receiver=Value(refs=frozenset({ref})),
                    )
                )
            elif obj.kind == "settings":
                results.append(self.fresh(state, node, frame, kind="configuration", lifetime="application"))
            elif obj.kind in {
                "model",
                "instance",
                "authorization",
                "state",
                "request_state",
                "connection",
            }:
                if attr in {"model_dump", "model_validate", "model_construct"}:
                    results.append(
                        Value(
                            symbol=f"{obj.type_name}.{attr}",
                            receiver=Value(refs=frozenset({ref})),
                        )
                    )
                else:
                    child = self.fresh(state, node, frame, kind="attribute", lifetime=obj.lifetime)
                    obj.fields[attr] = child
                    results.append(child)
            else:
                results.append(
                    Value(
                        symbol=f"{obj.type_name}.{attr}" if obj.type_name else attr,
                        receiver=Value(refs=frozenset({ref})),
                    )
                )
        if results:
            return self.combine(results)
        if value.symbol:
            return self.global_value(f"{value.symbol}.{attr}", state, frame)
        return UNKNOWN

    def joined_string(self, node, state: State, frame: Frame) -> Value:
        """An f-string whose parts are all known: literal text, and plain names or
        constants formatted without a conversion or format spec (``f"{ROUTE}/surveys"``).
        Anything else, such as a call inside the braces, stays unknown and is not
        evaluated, as before."""
        parts = []
        for part in node.values:
            if isinstance(part, nodes.Const) and isinstance(part.value, str):
                parts.append(part.value)
                continue
            if not (
                isinstance(part, nodes.FormattedValue)
                and part.conversion in (-1, None)
                and part.format_spec is None
                and isinstance(part.value, (nodes.Name, nodes.Const))
            ):
                return UNKNOWN
            value = self.eval(part.value, state, frame)
            if not value.known or not isinstance(value.constant, (str, int)) or isinstance(value.constant, bool):
                return UNKNOWN
            parts.append(str(value.constant))
        return self.constant("".join(parts))

    def eval(self, node, state: State, frame: Frame) -> Value:
        if node is None:
            return self.constant(None)
        if isinstance(node, nodes.Const):
            return self.constant(node.value) if isinstance(node.value, (str, int, bool, type(None))) else UNKNOWN
        if isinstance(node, nodes.Name):
            if node.name in frame.env:
                return frame.env[node.name]
            symbol = self.project.resolve(node) or self.module_global(node)
            function = self.project.functions.get(symbol)
            if function and isinstance(function.parent, FUNCTION):
                return Value(symbol=symbol, captures=tuple(frame.env.items()))
            return self.global_value(symbol or node.name, state, frame)
        if isinstance(node, nodes.Attribute):
            return self.attribute(self.eval(node.expr, state, frame), node.attrname, state, frame, node)
        if isinstance(node, nodes.Await):
            return self.eval(node.value, state, frame)
        if type(node) is nodes.Lambda and not node.args.arguments and isinstance(node.body, (nodes.Name, nodes.Attribute, nodes.Const)):
            # `lambda: surveys`: a value handed over unevaluated. Its body has no
            # effects, so it is evaluated here and returned when called
            # (a dependency provider: Provide(lambda: surveys)).
            return self.fresh(state, node, frame, kind="thunk", fields={"value": self.eval(node.body, state, frame)})
        if isinstance(node, (nodes.List, nodes.Tuple, nodes.Set)):
            values = []
            for item in node.elts:
                if isinstance(item, nodes.Starred):
                    expanded = self.eval(item.value, state, frame)
                    if not self.contents(expanded, state) and not expanded.refs:
                        self.note(
                            item,
                            "expanded sequence",
                            "Sequence contents are unresolved",
                        )
                    values.extend(self.contents(expanded, state))
                else:
                    values.append(self.eval(item, state, frame))
            return self.fresh(
                state,
                node,
                frame,
                kind="tuple" if isinstance(node, nodes.Tuple) else "list",
                fields={str(index): value for index, value in enumerate(values)},
            )
        if isinstance(node, nodes.Dict):
            fields = {}
            for key, value in node.items:
                if isinstance(key, nodes.DictUnpack):
                    fields.update(self.mapping(self.eval(value, state, frame), state))
                else:
                    evaluated = self.eval(key, state, frame)
                    if evaluated.known:
                        fields[str(evaluated.constant)] = self.eval(value, state, frame)
                    else:
                        self.note(
                            key,
                            "dictionary key",
                            "Dynamic configuration key is unresolved",
                        )
            return self.fresh(state, node, frame, kind="dict", fields=fields)
        if isinstance(node, nodes.DictComp) and len(node.generators) == 1:
            generator = node.generators[0]
            if not generator.is_async and not generator.ifs:
                iterable = self.eval(generator.iter, state, frame)
                if set(self.facts(iterable, state).kinds) & {"list", "tuple"}:
                    values = self.contents(iterable, state)
                    if len(values) <= 32:
                        # A lambda directly capturing the generator variable
                        # is late-bound by Python, unlike a closure returned
                        # by a per-instance factory. Do not invent identities.
                        if len(values) > 1 and any(node.value.nodes_of_class(nodes.Lambda)):
                            self.note(node, "DictComp", "Comprehension callback captures are unresolved")
                            return UNKNOWN
                        fields = {}
                        for value in values:
                            local = replace(frame, env=frame.env.copy())
                            self.store(generator.target, value, state, local)
                            key = self.eval(node.key, state, local)
                            if not key.known:
                                self.note(node, "DictComp", "Comprehension key is unresolved")
                                return UNKNOWN
                            fields[str(key.constant)] = self.eval(node.value, state, local)
                        return self.fresh(state, node, frame, kind="dict", fields=fields)
        if isinstance(node, nodes.Subscript):
            container, key = (
                self.eval(node.value, state, frame),
                self.eval(node.slice, state, frame),
            )
            if key.known:
                values = [state.heap[ref].fields.get(str(key.constant), UNKNOWN) for ref in container.refs if ref in state.heap]
                return self.combine(values)
            self.note(node, "subscript", "Dynamic key cannot preserve an object identity")
            return UNKNOWN
        if isinstance(node, nodes.IfExp):
            truth = self.truth(node.test, state, frame)
            if truth is not None:
                return self.eval(node.body if truth else node.orelse, state, frame)
            left, right = state.copy(), state.copy()
            a, b = (
                self.eval(node.body, left, frame),
                self.eval(node.orelse, right, frame),
            )
            return self.merge([Outcome(left, frame.env, a), Outcome(right, frame.env, b)], state)
        if isinstance(node, nodes.Call):
            target = self.eval(node.func, state, frame)
            args = []
            unresolved_binding = False
            for argument in node.args:
                if isinstance(argument, nodes.Starred):
                    value = self.eval(argument.value, state, frame)
                    args.extend(self.contents(value, state))
                    unresolved_binding |= not bool(set(self.facts(value, state).kinds) & {"tuple", "list"})
                else:
                    args.append(self.eval(argument, state, frame))
            kwargs = {}
            for keyword in node.keywords:
                value = self.eval(keyword.value, state, frame)
                if keyword.arg is None:
                    kwargs.update(self.mapping(value, state))
                    unresolved_binding |= self.facts(value, state).kinds != ("dict",)
                else:
                    kwargs[keyword.arg] = value
            if unresolved_binding:
                self.note(node, target.symbol, "Expanded call arguments are unresolved")
                self.invalidate([target, *args, *kwargs.values()], state)
                return UNKNOWN
            return self.call(target, args, kwargs, node, state, frame)
        if isinstance(node, nodes.UnaryOp) and node.op == "not":
            truth = self.truth(node.operand, state, frame)
            return self.constant(not truth) if truth is not None else UNKNOWN
        if isinstance(node, nodes.BinOp) and node.op == "+":
            # Strings joined from known constants are known: a route path built
            # from a module prefix (`ROUTE + "/surveys"`).
            left, right = self.eval(node.left, state, frame), self.eval(node.right, state, frame)
            if left.known and right.known and isinstance(left.constant, str) and isinstance(right.constant, str):
                return self.constant(left.constant + right.constant)
            return UNKNOWN
        if isinstance(node, (nodes.BoolOp, nodes.Compare, nodes.BinOp)):
            # Evaluate children for effects even when the condition/value is unknown.
            for child in node.get_children():
                self.eval(child, state, frame)
            return UNKNOWN
        if isinstance(node, nodes.JoinedStr):
            return self.joined_string(node, state, frame)
        if isinstance(node, nodes.FormattedValue):
            return UNKNOWN
        self.note(
            node,
            type(node).__name__,
            "Expression is outside the modeled FlowForm subset",
        )
        return UNKNOWN

    def truth(self, node, state, frame):
        if isinstance(node, nodes.BoolOp):
            if any(node.nodes_of_class(nodes.Call)):
                self.note(node, "condition", "Effectful short-circuit condition is unresolved")
                self.invalidate(frame.env.values(), state)
                return None
            values = [self.truth(value, state, frame) for value in node.values]
            if node.op == "and":
                return False if False in values else True if all(value is True for value in values) else None
            return True if True in values else False if all(value is False for value in values) else None
        if isinstance(node, nodes.Compare) and len(node.ops) == 1:
            left, right = (
                self.eval(node.left, state, frame),
                self.eval(node.ops[0][1], state, frame),
            )
            operator = node.ops[0][0]
            if left.known and right.known:
                if operator in {"is", "=="}:
                    return left.constant == right.constant
                if operator in {"is not", "!="}:
                    return left.constant != right.constant
            return None
        value = self.eval(node, state, frame)
        return bool(value.constant) if value.known else None

    def store(self, target, value, state, frame):
        if isinstance(target, nodes.AssignName):
            frame.env[target.name] = value
            return
        if isinstance(target, (nodes.Tuple, nodes.List)):
            values = self.contents(value, state)
            for index, item in enumerate(target.elts):
                self.store(
                    item,
                    values[index] if index < len(values) else UNKNOWN,
                    state,
                    frame,
                )
            return
        if isinstance(target, nodes.AssignAttr):
            owner, key = self.eval(target.expr, state, frame), target.attrname
        elif isinstance(target, nodes.Subscript):
            owner = self.eval(target.value, state, frame)
            index = self.eval(target.slice, state, frame)
            key = str(index.constant) if index.known else "*"
        else:
            self.note(target, "assignment", "Assignment target is unresolved")
            self.invalidate(frame.env.values(), state)
            return
        self.invalidate([owner], state)
        if "database_result" in self.facts(owner, state).kinds:
            for obj in state.heap.values():
                obj.authorization = None
        for ref in owner.refs:
            if ref in state.heap:
                state.heap[ref].fields[key] = value
        self.retention(owner, value, target, state, frame)

    def retention(self, owner, value, node, state, frame, kind=EventKind.RETENTION):
        for shared_ref, obj in sorted(state.heap.items()):
            if obj.lifetime != "application":
                continue
            if not (owner.refs & self.reachable([Value(refs=frozenset({shared_ref}))], state)):
                continue
            for ref in self.reachable([value], state):
                retained = state.heap[ref]
                if retained.lifetime in {
                    "request",
                    "job",
                    "unit",
                } and retained.kind in {
                    "session",
                    "connection",
                    "identity",
                    "authorization",
                }:
                    self.graph.events.append(
                        Event(
                            kind,
                            node,
                            self.source(node),
                            obj.type_name,
                            frame.context.name,
                            (self.facts(Value(refs=frozenset({ref})), state),),
                            frame.trace,
                            owner=self.facts(Value(refs=frozenset({shared_ref})), state),
                            detail=" -> ".join(
                                [
                                    obj.origin.describe(),
                                    self.source(node).describe(),
                                    retained.origin.describe(),
                                ]
                            ),
                            lifetime=frame.context.lifetime,
                            phase=frame.context.phase,
                        )
                    )
                    return

    def record(self, kind: EventKind, target, args, node, state, frame, **options):
        self.graph.events.append(
            Event(
                kind,
                node,
                self.source(node),
                target,
                frame.context.name,
                tuple(self.facts(value, state) for value in args),
                frame.trace,
                lifetime=frame.context.lifetime,
                phase=frame.context.phase,
                **options,
            )
        )

    def call(self, target, args, kwargs, node, state, frame):
        if target.receiver and not target.symbol.endswith((".model_validate", ".model_construct")):
            args = [target.receiver, *args]
        self.graph.edges.append(
            Edge(
                self.source(node),
                target.symbol or "<unresolved>",
                frame.context.name,
                "await" if isinstance(node.parent, nodes.Await) else "call",
                tuple((str(index), self.facts(value, state)) for index, value in enumerate(args))
                + tuple((name, self.facts(value, state)) for name, value in kwargs.items()),
                frame.trace,
                lifetime=frame.context.lifetime,
                phase=frame.context.phase,
            )
        )
        modeled = CALLS.model(Call(self, target, args, kwargs, node, state, frame))
        if modeled is not None:
            return modeled
        symbol = target.symbol
        model = symbol.removesuffix(".model_validate")
        if symbol.endswith(".model_validate") and self.project.is_model(model):
            self.record(
                EventKind.VALIDATION,
                model,
                args,
                node,
                state,
                frame,
                detail="options" if kwargs else "",
            )
            input_types = self.facts(args[0], state).types if args else ()
            if input_types and all(self.project.is_model_subtype(actual, model) for actual in input_types):
                # Pydantic normally returns an existing instance unchanged.
                # In particular, model_validate does not repair model_construct
                # or alias mutation when revalidate_instances is left at its default.
                return args[0]
            return self.fresh(
                state,
                node,
                frame,
                model,
                "model",
                validated=frozenset({model}),
                proof=(
                    *frame.trace,
                    f"Validated by {model} at {self.source(node).describe()}",
                ),
            )
        if symbol.endswith(".model_construct") and self.project.is_model(symbol.removesuffix(".model_construct")):
            return self.fresh(
                state,
                node,
                frame,
                symbol.removesuffix(".model_construct"),
                "model",
                fields=kwargs,
            )
        if symbol in self.project.classes:
            value = self.fresh(
                state,
                node,
                frame,
                symbol,
                "model" if self.project.is_model(symbol) else "instance",
                fields=kwargs.copy(),
                validated=frozenset({symbol}) if self.project.is_model(symbol) else frozenset(),
            )
            if frame.context.lifetime == "application" and not (self.project.is_value_type(symbol)):
                self.startup_types.add(symbol)
            elif symbol in self.startup_types:
                # A startup-owned class constructed again in another context.
                self.record(EventKind.CONSTRUCTION, symbol, args, node, state, frame)
            cls = self.project.classes[symbol]
            for statement in cls.body:
                if isinstance(statement, nodes.AnnAssign) and isinstance(statement.target, nodes.AssignName) and statement.value:
                    default = self.eval(statement.value, state, frame)
                    state.heap[next(iter(value.refs))].fields.setdefault(statement.target.name, default)
            initializer = self.project.functions.get(f"{symbol}.__init__")
            if initializer:
                self.invoke(initializer.qname(), [value, *args], kwargs, state, frame, node)
            return value
        if a.is_repository_symbol(symbol):
            if a.is_repository_read(symbol):
                key = (
                    symbol,
                    tuple(self.key(value) for value in args),
                    tuple(sorted((name, self.key(value)) for name, value in kwargs.items())),
                )
                previous = state.reads.get(key)
                if previous and not (previous.result.refs & self.reachable(frame.env.values(), state)):
                    previous = None
                self.record(EventKind.READ, symbol, args, node, state, frame, previous=previous)
                result = self.fresh(
                    state,
                    node,
                    frame,
                    kind="database_result",
                    proof=(*frame.trace, self.source(node).describe()),
                )
                state.reads[key] = Read(result, self.source(node), frame.trace)
                self.app.permission_lookup(symbol, args, kwargs, node, state, frame)
                return result
            self.record(EventKind.WRITE, symbol, args, node, state, frame)
            self.invalidate([*args, *kwargs.values()], state)
            for obj in state.heap.values():
                obj.authorization = None
            return UNKNOWN
        if symbol in self.project.functions:
            function = self.project.functions[symbol]
            if isinstance(function, nodes.AsyncFunctionDef) and not isinstance(node.parent, nodes.Await):
                runner = node.parent
                if not (isinstance(runner, nodes.Call) and self.project.resolve(runner.func) == "asyncio.run"):
                    self.note(
                        node,
                        symbol,
                        "Coroutine is neither awaited nor passed to the modeled worker runner",
                    )
                    self.invalidate([*args, *kwargs.values()], state)
                    return UNKNOWN
            return self.invoke(symbol, args, kwargs, state, frame, node, captures=target.captures)
        if symbol in v.PURE_BUILTINS:
            return UNKNOWN
        # FlowCheck models the repository, not its libraries: a resolved library
        # call is treated conservatively below but is not a coverage gap.
        if not (symbol and self.project.is_external(symbol)):
            self.note(
                node,
                symbol or node.func.as_string(),
                "Call target or its effects are unresolved",
            )
        self.invalidate([target, *args, *kwargs.values()], state)
        application_roots = [Value(refs=frozenset({ref})) for ref, obj in state.heap.items() if obj.lifetime == "application"]
        self.invalidate(application_roots, state)
        for obj in state.heap.values():
            obj.authorization = None
        callbacks = [*args, *kwargs.values()]
        callbacks.extend(value for ref in self.reachable(callbacks, state) for value in state.heap[ref].fields.values())
        self.graph.opaque_callbacks.update(value.symbol for value in callbacks if value.symbol in self.project.functions)
        return UNKNOWN

    @staticmethod
    def key(value):
        return ("constant", type(value.constant).__name__, value.constant) if value.known else (value.symbol, tuple(sorted(value.refs)))

    def invoke(self, name, args, kwargs, state, caller, node, captures=()):
        function = self.project.functions[name]
        self.visited.add(name)
        self.invocations += 1
        for decorator in function.decorators.nodes if function.decorators else ():
            expression = decorator.func if isinstance(decorator, nodes.Call) else decorator
            if self.project.resolve(expression) not in v.TRANSPARENT_DECORATORS:
                self.note(node, name, "Decorator effects are unresolved")
                self.invalidate([*args, *kwargs.values(), *(value for _, value in captures)], state)
                return UNKNOWN
        if name in caller.stack or len(caller.stack) >= 12 or self.invocations > 2500:
            self.note(node, name, "Recursive call or execution budget exceeded")
            self.invalidate([*args, *kwargs.values()], state)
            return UNKNOWN
        # Astroid leaves these as None only for functions built from live objects.
        signature = function.args
        positional = [*signature.posonlyargs, *(signature.args or [])]
        defaults = signature.defaults or []
        kw_defaults = signature.kw_defaults or []
        parameters = [*positional, *signature.kwonlyargs]
        env = {
            **dict(captures),
            **{argument.name: args[index] if index < len(args) else kwargs.get(argument.name, UNKNOWN) for index, argument in enumerate(positional)},
            **{argument.name: kwargs.get(argument.name, UNKNOWN) for argument in signature.kwonlyargs},
        }
        if signature.vararg:
            env[signature.vararg] = self.fresh(
                state,
                function,
                caller,
                kind="tuple",
                fields={str(index): value for index, value in enumerate(args[len(positional) :])},
            )
        # Defaults are evaluated only for omitted, supported named parameters.
        for argument, default in zip(positional[len(positional) - len(defaults) :], defaults, strict=True):
            if argument.name not in kwargs and positional.index(argument) >= len(args):
                if isinstance(default, (nodes.Const, nodes.Name)):
                    env[argument.name] = self.eval(default, state, caller)
                    if self.facts(env[argument.name], state).validated:
                        self.note(
                            default,
                            name,
                            "Object default validity across executions is unresolved",
                        )
                        self.invalidate([env[argument.name]], state)
                else:
                    self.note(
                        default,
                        name,
                        "Mutable or effectful default expression is unresolved",
                    )
                    env[argument.name] = UNKNOWN
        for argument, default in zip(signature.kwonlyargs, kw_defaults, strict=False):
            if default is not None and argument.name not in kwargs and env[argument.name] == UNKNOWN:
                if isinstance(default, (nodes.Const, nodes.Name)):
                    env[argument.name] = self.eval(default, state, caller)
                    if self.facts(env[argument.name], state).validated:
                        self.note(
                            default,
                            name,
                            "Object default validity across executions is unresolved",
                        )
                        self.invalidate([env[argument.name]], state)
                else:
                    self.note(
                        default,
                        name,
                        "Mutable or effectful default expression is unresolved",
                    )
        for argument in parameters:
            if env[argument.name] == UNKNOWN:
                env[argument.name] = self.fresh(state, function, caller, kind="parameter", lifetime="unknown")
        trace = (*caller.trace, f"{self.source(node).describe()} -> {name}")
        frame = Frame(name, function, env, caller.context, trace, (*caller.stack, name))
        bound_facts = tuple((argument.name, self.facts(env[argument.name], state)) for argument in parameters)
        outcomes = self.block(function.body, state.copy(), frame)
        result = self.merge(outcomes, state)
        self.graph.edges.append(
            Edge(
                self.source(node),
                name,
                caller.context.name,
                "binding",
                bound_facts,
                trace,
                self.facts(result, state),
                lifetime=caller.context.lifetime,
                phase=caller.context.phase,
            )
        )
        return result

    def block(self, statements, state, frame):
        outcomes = [Outcome(state, frame.env.copy())]
        for statement in statements:
            next_outcomes = []
            for outcome in outcomes:
                if outcome.stopped:
                    next_outcomes.append(outcome)
                    continue
                current = replace(frame, env=outcome.env)
                next_outcomes.extend(self.statement(statement, outcome.state, current))
            if len(next_outcomes) > 32:
                self.note(statement, frame.name, "Branch budget exceeded; facts invalidated")
                self.invalidate(frame.env.values(), state)
                return [Outcome(state, frame.env.copy(), UNKNOWN, True)]
            outcomes = next_outcomes
        return outcomes

    def statement(self, node, state, frame):
        def normal():
            return [Outcome(state, frame.env)]

        if isinstance(node, (nodes.Assign, nodes.AnnAssign)):
            value = self.eval(node.value, state, frame)
            for target in node.targets if isinstance(node, nodes.Assign) else [node.target]:
                self.store(target, value, state, frame)
            return normal()
        if isinstance(node, nodes.Expr):
            if isinstance(node.value, (nodes.Yield, nodes.YieldFrom)):
                return [
                    Outcome(
                        state,
                        frame.env,
                        self.eval(node.value.value, state, frame),
                        True,
                        yielded=True,
                    )
                ]
            self.eval(node.value, state, frame)
            return normal()
        if isinstance(node, nodes.Return):
            return [Outcome(state, frame.env, self.eval(node.value, state, frame), True)]
        if isinstance(node, nodes.Raise):
            return [Outcome(state, frame.env, UNKNOWN, True, True)]
        if isinstance(node, nodes.If):
            truth = self.truth(node.test, state, frame)
            choices = [node.body] if truth is True else [node.orelse] if truth is False else [node.body, node.orelse]
            return [outcome for choice in choices for outcome in self.block(choice, state.copy(), replace(frame, env=frame.env.copy()))]
        if isinstance(node, (nodes.With, nodes.AsyncWith)):
            resources = []
            for expression, target in node.items:
                value = self.eval(expression, state, frame)
                resources.append(value)
                if target:
                    self.store(target, value, state, frame)
            state.reads.clear()
            outcomes = self.block(node.body, state, frame)
            for outcome in outcomes:
                outcome.state.reads.clear()
                if outcome.yielded:
                    continue
                for value in resources:
                    for ref in value.refs:
                        obj = outcome.state.heap.get(ref)
                        if obj and obj.kind == "session":
                            obj.closed = True
            return outcomes
        if isinstance(node, nodes.Try):
            before = state.copy()
            outcomes = self.block(node.body, state, frame)
            if node.orelse:
                outcomes = [
                    child
                    for outcome in outcomes
                    for child in ([outcome] if outcome.stopped else self.block(node.orelse, outcome.state, replace(frame, env=outcome.env)))
                ]
            for handler in node.handlers:
                outcomes.extend(
                    self.block(
                        handler.body,
                        before.copy(),
                        replace(frame, env=frame.env.copy()),
                    )
                )
            if node.finalbody:
                final = []
                for outcome in outcomes:
                    if outcome.yielded:
                        final.append(outcome)
                        continue
                    for cleanup in self.block(node.finalbody, outcome.state, replace(frame, env=outcome.env)):
                        final.append(cleanup if cleanup.stopped else replace(outcome, state=cleanup.state, env=cleanup.env))
                outcomes = final
            return outcomes
        if isinstance(node, nodes.For):
            values = self.contents(self.eval(node.iter, state, frame), state)
            if len(values) <= 8 and values:
                outcomes = [Outcome(state, frame.env)]
                for value in values:
                    next_outcomes = []
                    for outcome in outcomes:
                        if outcome.stopped:
                            next_outcomes.append(outcome)
                            continue
                        iteration = replace(frame, env=outcome.env)
                        self.store(node.target, value, outcome.state, iteration)
                        next_outcomes.extend(self.block(node.body, outcome.state, iteration))
                    outcomes = next_outcomes
                return outcomes
            self.note(node, "loop", "Only fixed, small configuration sequences are modeled")
            self.invalidate(frame.env.values(), state)
            return normal()
        if isinstance(
            node,
            (nodes.Pass, nodes.Import, nodes.ImportFrom, *FUNCTION, nodes.ClassDef),
        ):
            return normal()
        self.note(
            node,
            type(node).__name__,
            "Statement is outside the modeled FlowForm subset",
        )
        self.invalidate(frame.env.values(), state)
        return normal()

    def build(self) -> ExecutionGraph:
        self.app.build()
        # Uncalled free functions are context-free roots. An annotation alone
        # never seeds a validated DTO, request lifetime or authorization fact.
        incoming = {self.project.resolve(call.func) for calls in self.project.calls.values() for call in calls}
        for name, function in sorted(self.project.functions.items()):
            if (
                name in self.visited
                or name in incoming
                or isinstance(function.parent, nodes.ClassDef)
                or not name.startswith(a.UNBOUND_ROOT_PACKAGES)
            ):
                continue
            context = Context(name, "unknown", "unbound")
            frame = Frame(name, function, {}, context)
            self.invoke(name, [], {}, self.base.copy(), frame, function)
        pending = sorted(self.graph.opaque_callbacks)
        while pending:
            current = pending.pop()
            for call in self.project.calls.get(current, ()):
                target = self.project.resolve(call.func)
                if target in self.project.functions and target not in self.graph.opaque_callbacks:
                    self.graph.opaque_callbacks.add(target)
                    pending.append(target)
        return self.graph


def build_execution(project: Project) -> ExecutionGraph:
    return Execution(project).build()
