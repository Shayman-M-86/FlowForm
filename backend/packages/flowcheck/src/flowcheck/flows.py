"""Value provenance: where values come from and which conditions decide what runs.

``ctx.graph.flows`` is a dependence graph over every function, module and class
body in app/, built from the syntax alone (it covers code no entry point reaches,
unlike the semantic execution model). Its nodes are ``Point``s:

    parameter    a function parameter
    definition   one assignment to a local name
    global       a module-level name (every assignment to it)
    field        a class attribute or ``self.<name>`` (every assignment to it)
    symbol       a referenced class, function or external name (litestar's
                 HTTP_404_NOT_FOUND, ...)
    call         the result of one call
    argument     one argument passed to an app function
    return       everything a function returns or yields
    guard        a condition: an ``if``/``while``/``match``/``assert`` test, a loop
                 over a sequence, an ``except`` clause
    raise        one ``raise`` statement

Edges say "the target depends on the source", with a ``kind``:

    data      the source's value is used to compute the target
    control   the source is the innermost guard deciding whether the target runs
              (a guard clause, ``if x: return``, guards the rest of the block)
    argument  an argument bound to the callee's parameter (``call`` names the
              call point, so traversals match calls with returns)
    return    a callee's return point feeding a call's result

Queries are context sensitive: following a value into ``response_for`` from
``application_error`` comes back out through ``application_error``'s call, not
through every caller of ``response_for``.

    flows = ctx.graph.flows
    status = flows.point(call_node)            # the point for an Astroid node
    flows.origins(status)                      # backward slice: everything it depends on
    flows.sources(status)                      # the leaves of that slice
    flows.guards(flows.point(write_call))      # the conditions deciding it runs
    flows.affects(flows.parameter(fn, "x"))    # forward slice
    flows.chain(source, target)                # one dependence path, for evidence

Limits (all over-approximate, so a "does not depend" answer is the reliable
one): calls on values whose class is unknown (``self.repo.get(x)``) are treated
as external, so their result depends on every argument and the receiver;
mutating a local through a method call (``items.append(x)``) makes the local
depend on the arguments; containers are not field sensitive (``d["a"]``
depends on all of ``d``).
"""

from dataclasses import dataclass
from functools import cached_property

import networkx as nx
from astroid import nodes

from flowcheck.syntax import FUNCTION, parameters, unawait

DATA, CONTROL, ARGUMENT, RETURN = "data", "control", "argument", "return"
COMPREHENSIONS = (nodes.ListComp, nodes.SetComp, nodes.DictComp, nodes.GeneratorExp)
DEPTH = 8  # nested calls a query follows before treating a call as opaque
# Methods that change their receiver in place (containers, sessions, sets).
MUTATORS = frozenset(
    {
        "append", "extend", "insert", "add", "add_all", "update", "setdefault",
        "pop", "remove", "discard", "clear", "sort", "reverse", "merge", "delete",
    }
)  # fmt: skip


@dataclass(frozen=True, order=True)
class Point:
    kind: str
    symbol: str  # the function, module or class it belongs to (or names)
    name: str  # variable, parameter, field, callee, condition or exception
    path: str = ""
    line: int = 0
    column: int = 0

    def describe(self) -> str:
        text = {
            "parameter": f"parameter {self.name} of {self.symbol}",
            "definition": f"{self.name} in {self.symbol}",
            "global": f"{self.symbol}.{self.name}",
            "field": f"{self.symbol}.{self.name}",
            "symbol": self.symbol,
            "call": f"{self.name}(...) in {self.symbol}",
            "argument": f"argument {self.name}",
            "return": f"return of {self.symbol}",
            "guard": f"condition `{self.name}` in {self.symbol}",
            "raise": f"raise {self.name} in {self.symbol}",
        }[self.kind]
        return f"{text} ({self.path}:{self.line})" if self.path else text


@dataclass
class Scope:
    symbol: str
    kind: str  # function, module or class
    env: dict[str, frozenset[Point]]
    guards: tuple[Point, ...] = ()

    def branch(self, guard: Point | None = None) -> Scope:
        guards = (*self.guards, guard) if guard else self.guards
        return Scope(self.symbol, self.kind, self.env.copy(), guards)


def union(envs: list[dict[str, frozenset[Point]]]) -> dict[str, frozenset[Point]]:
    merged: dict[str, frozenset[Point]] = {}
    for env in envs:
        for name, points in env.items():
            merged[name] = merged.get(name, frozenset()) | points
    return merged


def label(node, limit=60) -> str:
    text = " ".join(node.as_string().split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


class Flows:
    def __init__(self, project, types=None):
        self.project = project
        # Optional type server: resolves method calls on values whose class
        # the syntax does not show (``grant.applies_to()``).
        self.types = types
        self.methods = {function.name for function in project.functions.values() if isinstance(function.parent, nodes.ClassDef)}
        self.graph = nx.DiGraph()
        self.at: dict[nodes.NodeNG, Point] = {}
        self.nodes: dict[Point, nodes.NodeNG] = {}  # the node each point came from
        self.bound: dict[Point, list[Point]] = {}  # call -> its argument points
        self.callers: dict[str, set[Point]] = {}
        for module, tree in sorted(project.modules.items()):
            self.block(tree.body, Scope(module, "module", {}))
        for name, cls in sorted(project.classes.items()):
            self.block(cls.body, Scope(name, "class", {}))
        for name, function in sorted(project.functions.items()):
            self.walk_function(name, function)

    # Points ----------------------------------------------------------------------

    def path(self, node) -> str:
        return self.project.paths.get(node.root().name, "")

    def make(self, kind, symbol, name, node=None) -> Point:
        point = (
            Point(
                kind,
                symbol,
                name,
                self.path(node),
                node.lineno or 0,
                node.col_offset or 0,
            )
            if node is not None
            else Point(kind, symbol, name)
        )
        if point not in self.graph:
            self.graph.add_node(point, code=label(node) if node is not None else "")
            if node is not None:
                self.nodes[point] = node
        return point

    def link(self, sources, target: Point, scope: Scope | None = None, kind=DATA):
        for source in sources:
            if source != target:
                self.graph.add_edge(source, target, kind=kind)
        if scope and scope.guards and scope.guards[-1] != target:
            self.graph.add_edge(scope.guards[-1], target, kind=CONTROL)

    def global_point(self, module: str, name: str) -> Point:
        definitions = self.project.modules[module].locals.get(name, ())
        return self.make("global", module, name, definitions[0] if definitions else None)

    def field_point(self, cls: str, name: str) -> Point:
        owner = self.field_owner(cls, name)
        definitions = self.project.classes[owner].locals.get(name, ())
        return self.make(
            "field",
            owner,
            name,
            definitions[0] if definitions else self.project.classes[owner],
        )

    def field_owner(self, cls: str, name: str) -> str:
        """The class itself, or the nearest app ancestor defining ``name``."""
        if name in self.project.classes[cls].locals:
            return cls
        for ancestor in sorted(self.project.ancestors(cls)):
            if ancestor in self.project.classes and name in self.project.classes[ancestor].locals:
                return ancestor
        return cls

    def symbol_point(self, qualified: str) -> Point:
        definition = self.project.functions.get(qualified) or self.project.classes.get(qualified)
        return self.make("symbol", qualified, "", definition)

    def parameter(self, function: str, name: str) -> Point | None:
        """The point for a parameter of an app function."""
        node = self.project.functions.get(function)
        argument = next((arg for arg in node.args.arguments if arg.name == name), None) if node else None
        return self.make("parameter", function, name, argument) if argument else None

    def returns(self, function: str) -> Point:
        """Everything ``function`` returns or yields."""
        return self.make("return", function, "", self.project.functions[function])

    def point(self, node) -> Point | None:
        """The point an Astroid node produced: a call, an assigned name, a
        return, raise or condition statement, or a function (its return)."""
        if isinstance(node, FUNCTION) and node.qname() in self.project.functions:
            return self.returns(node.qname())
        return self.at.get(unawait(node)) or (self.at.get(node.test) if isinstance(node, (nodes.If, nodes.While)) else None)

    def argument(self, call: nodes.Call, key: str | int) -> Point | None:
        """The point for one argument of an external call, by keyword or position."""
        value = call.args[key] if isinstance(key, int) and key < len(call.args) else next((k.value for k in call.keywords if k.arg == key), None)
        return self.at.get(value) if value is not None else None

    def functions_in(self, start: Point) -> set[str]:
        """App functions referenced in ``start``'s backward slice: the callbacks
        a registration hands over, through builders and dictionaries."""
        return {point.symbol for point in self.origins(start, control=False) if point.kind == "symbol" and point.symbol in self.project.functions}

    def points(self, path: str, line: int) -> list[Point]:
        """Every point at a source line, for exploration."""
        return sorted(p for p in self.graph if p.path == path and p.line == line)

    # Functions and bodies --------------------------------------------------------

    def walk_function(self, name: str, function):
        scope = Scope(name, "function", {})
        signature = function.args
        positional = [*signature.posonlyargs, *(signature.args or [])]
        values = signature.defaults or []
        defaults = {arg.name: default for arg, default in zip(positional[len(positional) - len(values) :], values, strict=True)}
        defaults.update(
            (arg.name, default) for arg, default in zip(signature.kwonlyargs, signature.kw_defaults or [], strict=False) if default is not None
        )
        for argument in signature.arguments:
            point = self.make("parameter", name, argument.name, argument)
            self.at[argument] = point
            if argument.name in defaults:
                self.link(self.expr(defaults[argument.name], scope), point)
            scope.env[argument.name] = frozenset({point})
        self.returns(name)
        self.block(function.body, scope)

    def block(self, statements, scope: Scope) -> bool:
        """Walk statements in order; True when every path stops (return, raise,
        break or continue) before the end."""
        for statement in statements:
            if self.statement(statement, scope):
                return True
        return False

    def merge(self, scope: Scope, branches: list[tuple[Scope, bool]]) -> bool:
        live = [branch for branch, stopped in branches if not stopped]
        if not live:
            return True
        scope.env = union([branch.env for branch in live])
        return False

    def guard(self, node, scope: Scope, name: str | None = None) -> Point:
        point = self.make("guard", scope.symbol, name or label(node), node)
        self.at[node] = point
        self.link(self.expr(node, scope), point, scope)
        return point

    def statement(self, node, scope: Scope) -> bool:  # noqa: C901 - one case per statement
        if isinstance(node, (nodes.Assign, nodes.AnnAssign)):
            if node.value is None:
                return False
            inputs = self.expr(node.value, scope)
            targets = node.targets if isinstance(node, nodes.Assign) else [node.target]
            for target in targets:
                self.store(target, inputs, scope)
            return False
        if isinstance(node, nodes.AugAssign):
            inputs = self.expr(node.value, scope) | self.load(node.target, scope)
            self.store(node.target, inputs, scope)
            return False
        if isinstance(node, nodes.Expr):
            inputs = self.expr(node.value, scope)
            self.mutation(unawait(node.value), inputs, scope)
            return False
        if isinstance(node, nodes.Return):
            point = self.returns(scope.symbol) if scope.kind == "function" else None
            inputs = self.expr(node.value, scope) if node.value else frozenset()
            if point:
                self.at[node] = point
                self.link(inputs, point, scope)
            return True
        if isinstance(node, nodes.Raise):
            raised = node.exc.func if isinstance(node.exc, nodes.Call) else node.exc
            point = self.make("raise", scope.symbol, label(raised) if raised else "(re-raise)", node)
            self.at[node] = point
            inputs = self.expr(node.exc, scope) if node.exc else frozenset()
            if node.cause:
                inputs |= self.expr(node.cause, scope)
            self.link(inputs, point, scope)
            return True
        if isinstance(node, (nodes.Break, nodes.Continue)):
            return True
        if isinstance(node, nodes.Assert):
            scope.guards = (*scope.guards, self.guard(node.test, scope))
            return False
        if isinstance(node, nodes.If):
            guard = self.guard(node.test, scope)
            body, orelse = scope.branch(guard), scope.branch(guard)
            stopped = self.block(node.body, body), self.block(node.orelse, orelse)
            if self.merge(scope, [(body, stopped[0]), (orelse, stopped[1])]):
                return True
            if any(stopped):  # a guard clause decides the rest of the block
                scope.guards = (*scope.guards, guard)
            return False
        if isinstance(node, (nodes.For, nodes.AsyncFor, nodes.While)):
            return self.loop(node, scope)
        if isinstance(node, (nodes.With, nodes.AsyncWith)):
            for expression, target in node.items:
                inputs = self.expr(expression, scope)
                if target:
                    self.store(target, inputs, scope)
            return self.block(node.body, scope)
        if isinstance(node, (nodes.Try, nodes.TryStar)):
            return self.attempt(node, scope)
        if isinstance(node, nodes.Match):
            return self.match(node, scope)
        if isinstance(node, nodes.Delete):
            for target in node.targets:
                if isinstance(target, nodes.DelName):
                    scope.env.pop(target.name, None)
            return False
        return False  # pass, imports, global, nested definitions (walked on their own)

    def loop(self, node, scope: Scope) -> bool:
        test = node.test if isinstance(node, nodes.While) else node.iter
        name = None if isinstance(node, nodes.While) else f"for {label(node.target)} in {label(node.iter)}"
        guard = self.guard(test, scope, name)
        before = scope.env.copy()
        body = scope.branch(guard)
        for _ in range(2):  # a second pass carries definitions around the loop
            if not isinstance(node, nodes.While):
                self.store(node.target, frozenset({guard}), body)
            self.block(node.body, body)
            body.env = union([before, body.env])
            if isinstance(node, nodes.While):
                # A while test runs again after each pass: what the body defines
                # reaches it (`while batch := fetch(after): ... after = ...`).
                self.guard(test, Scope(scope.symbol, scope.kind, body.env, scope.guards), name)
        scope.env = body.env
        return self.block(node.orelse, scope) if node.orelse else False

    def attempt(self, node, scope: Scope) -> bool:
        before = scope.env.copy()
        body = scope.branch()
        stopped = self.block(node.body, body)
        branches = []
        if not stopped and node.orelse:
            stopped = self.block(node.orelse, body)
        branches.append((body, stopped))
        for handler in node.handlers:
            caught = label(handler.type) if handler.type else "everything"
            guard = self.make("guard", scope.symbol, f"except {caught}", handler)
            self.at[handler] = guard
            self.link(self.expr(handler.type, scope) if handler.type else (), guard, scope)
            branch = Scope(
                scope.symbol,
                scope.kind,
                union([before, body.env]),
                (*scope.guards, guard),
            )
            if handler.name:
                self.store(handler.name, frozenset({guard}), branch)
            branches.append((branch, self.block(handler.body, branch)))
        all_stop = self.merge(scope, branches)
        if node.finalbody:
            if all_stop:
                scope.env = union([before, body.env])
            return self.block(node.finalbody, scope) or all_stop
        return all_stop

    def match(self, node, scope: Scope) -> bool:
        subject = self.expr(node.subject, scope)
        branches = []
        for case in node.cases:
            name = f"case {label(case.pattern)}"
            guard = self.make("guard", scope.symbol, name, case)
            self.at[case] = guard
            inputs = subject | self.expr(case.pattern, scope)
            if case.guard:
                inputs |= self.expr(case.guard, scope)
            self.link(inputs, guard, scope)
            branch = scope.branch(guard)
            for capture in case.pattern.nodes_of_class(nodes.AssignName):
                self.store(capture, frozenset({guard}), branch)
            branches.append((branch, self.block(case.body, branch)))
        irrefutable = any(isinstance(case.pattern, nodes.MatchAs) and case.pattern.pattern is None for case in node.cases)
        if not irrefutable:
            branches.append((scope.branch(), False))
        return self.merge(scope, branches)

    # Assignments ------------------------------------------------------------------

    def store(self, target, inputs: frozenset[Point], scope: Scope):
        if isinstance(target, nodes.AssignName):
            if scope.kind == "module":
                point = self.global_point(scope.symbol, target.name)
            elif scope.kind == "class":
                point = self.field_point(scope.symbol, target.name)
            else:
                point = self.make("definition", scope.symbol, target.name, target)
            self.at[target] = point
            self.link(inputs, point, scope)
            scope.env[target.name] = frozenset({point})
        elif isinstance(target, (nodes.Tuple, nodes.List)):
            for item in target.elts:
                self.store(item, inputs, scope)
        elif isinstance(target, nodes.Starred):
            self.store(target.value, inputs, scope)
        elif isinstance(target, nodes.AssignAttr):
            cls = self.self_class(target.expr)
            if cls:
                point = self.field_point(cls, target.attrname)
                self.at[target] = point
                self.link(inputs, point, scope)
            else:
                self.update(target.expr, inputs | self.expr(target.expr, scope), target, scope)
        elif isinstance(target, nodes.Subscript):
            inputs |= self.expr(target.slice, scope)
            self.update(target.value, inputs | self.expr(target.value, scope), target, scope)

    def update(self, owner, inputs: frozenset[Point], node, scope: Scope):
        """``owner`` was changed in place (an attribute, item or method call):
        later reads of it depend on ``inputs`` too. A nested owner
        (``app.state.x = v``) changes the object its chain starts from."""
        while isinstance(owner, (nodes.Attribute, nodes.Subscript)):
            if isinstance(owner, nodes.Attribute) and (cls := self.self_class(owner.expr)):
                self.link(inputs, self.field_point(cls, owner.attrname), scope)
                return
            owner = owner.expr if isinstance(owner, nodes.Attribute) else owner.value
        if isinstance(owner, nodes.Name):
            if owner.name in scope.env and scope.kind == "function":
                point = self.make("definition", scope.symbol, owner.name, node)
                self.link(inputs, point, scope)
                scope.env[owner.name] = frozenset({point})
            else:
                for point in self.load(owner, scope):
                    if point.kind in {"global", "field"}:
                        self.link(inputs, point, scope)

    def mutation(self, value, inputs: frozenset[Point], scope: Scope):
        """``items.append(x)``: a mutating method call on a local or global that
        no app function models changes its receiver."""
        if (
            isinstance(value, nodes.Call)
            and isinstance(value.func, nodes.Attribute)
            and value.func.attrname in MUTATORS
            and isinstance(value.func.expr, nodes.Name)
            and not self.target(value)[0]
        ):
            self.update(value.func.expr, inputs, value, scope)

    def load(self, target, scope: Scope) -> frozenset[Point]:
        if isinstance(target, nodes.AssignName):
            if target.name in scope.env:
                return scope.env[target.name]
            return self.definitions(target, scope)
        if isinstance(target, nodes.AssignAttr):
            cls = self.self_class(target.expr)
            return frozenset({self.field_point(cls, target.attrname)}) if cls else self.expr(target.expr, scope)
        return self.expr(target, scope)

    # Expressions -------------------------------------------------------------------

    def expr(self, node, scope: Scope) -> frozenset[Point]:
        """The points an expression's value depends on (creating call points)."""
        if node is None or isinstance(node, nodes.Const):
            return frozenset()
        if isinstance(node, nodes.Name):
            if node.name in scope.env:
                return scope.env[node.name]
            return self.definitions(node, scope)
        if isinstance(node, nodes.Attribute):
            return self.attribute(node, scope)
        if isinstance(node, nodes.Call):
            return frozenset({self.call(node, scope)})
        if isinstance(node, (nodes.Yield, nodes.YieldFrom)):
            if scope.kind == "function":
                self.link(self.expr(node.value, scope), self.returns(scope.symbol), scope)
            return frozenset()
        if isinstance(node, nodes.NamedExpr):
            inputs = self.expr(node.value, scope)
            self.store(node.target, inputs, scope)
            return inputs
        if isinstance(node, COMPREHENSIONS):
            inner = scope.branch()
            inputs: frozenset[Point] = frozenset()
            for generator in node.generators:
                iterated = self.expr(generator.iter, inner)
                inputs |= iterated
                for name in generator.target.nodes_of_class(nodes.AssignName):
                    inner.env[name.name] = iterated
                for condition in generator.ifs:
                    inputs |= self.expr(condition, inner)
            if isinstance(node, nodes.DictComp):
                return inputs | self.expr(node.key, inner) | self.expr(node.value, inner)
            return inputs | self.expr(node.elt, inner)
        if isinstance(node, nodes.Lambda):
            return self.expr(node.body, scope)
        found: frozenset[Point] = frozenset()
        for child in node.get_children():
            found |= self.expr(child, scope)
        return found

    def definitions(self, node, _scope: Scope) -> frozenset[Point]:
        """A name not bound in the current walk: a global, field, closure,
        parameter or imported symbol."""
        try:
            _, found = node.lookup(node.name)
        except Exception:  # astroid can fail on unusual scopes
            return frozenset()
        points: set[Point] = set()
        for definition in found:
            points |= self.definition(definition, node)
        return frozenset(points)

    def definition(self, definition, reference) -> set[Point]:
        root = definition.root().name
        if isinstance(definition, (nodes.Import, nodes.ImportFrom)):
            return self.symbol(self.project.resolve(reference))
        if root not in self.project.modules:
            return set()  # builtins
        if isinstance(definition, (*FUNCTION, nodes.ClassDef)):
            return {self.symbol_point(definition.qname())}
        if not isinstance(definition, nodes.AssignName):
            return set()
        owner = definition.scope()
        if isinstance(owner, nodes.Module):
            return {self.global_point(owner.name, definition.name)}
        if isinstance(owner, nodes.ClassDef):
            return {self.field_point(owner.qname(), definition.name)}
        if isinstance(owner, FUNCTION) and owner.qname() in self.project.functions:
            if isinstance(definition.parent, nodes.Arguments):
                return {self.make("parameter", owner.qname(), definition.name, definition)}
            return {self.make("definition", owner.qname(), definition.name, definition)}
        return set()  # lambda and comprehension variables

    def symbol(self, qualified: str) -> set[Point]:
        if not qualified:
            return set()
        module, _, name = qualified.rpartition(".")
        tree = self.project.modules.get(module)
        if tree is not None and any(isinstance(item, nodes.AssignName) for item in tree.locals.get(name, ())):
            return {self.global_point(module, name)}
        return {self.symbol_point(qualified)}

    def attribute(self, node, scope: Scope) -> frozenset[Point]:
        cls = self.self_class(node.expr)
        if cls:  # this object's field: depends on the field and on the object
            return frozenset({self.field_point(cls, node.attrname)}) | self.expr(node.expr, scope)
        inputs = frozenset() if self.imported(node.expr) else self.expr(node.expr, scope)
        for owner in self.classes_of(node.expr):
            if node.attrname in self.project.classes[self.field_owner(owner, node.attrname)].locals:
                inputs |= {self.field_point(owner, node.attrname)}
        resolved = self.project.resolve(node)
        module, _, name = resolved.rpartition(".")
        if module in self.project.modules:
            inputs |= self.symbol(resolved)
        elif module in self.project.classes and name in self.project.classes[module].locals:
            inputs |= {self.field_point(module, name)}
        return inputs

    # Calls -------------------------------------------------------------------------

    def call(self, node: nodes.Call, scope: Scope) -> Point:
        function, bound = self.target(node)
        callee = function or self.project.resolve(node.func) or label(node.func, 40)
        point = self.make("call", scope.symbol, callee, node)
        self.at[node] = point
        receiver = (
            self.expr(node.func.expr, scope)
            if isinstance(node.func, nodes.Attribute)
            else (self.expr(node.func, scope) if not isinstance(node.func, nodes.Name) else frozenset())
        )
        if isinstance(node.func, nodes.Name) and node.func.name in scope.env:
            receiver = scope.env[node.func.name]  # a local callable
        if isinstance(node.func, nodes.Attribute) and self.imported(node.func.expr):
            receiver = frozenset()  # sys.exception(): a namespace, not a value
        if not function:
            # Each argument of an external call gets its own point, so a rule can
            # ask what reaches ``Litestar(exception_handlers=...)``.
            self.link(receiver, point, scope)
            given = [
                *((str(index), argument) for index, argument in enumerate(node.args)),
                *((keyword.arg or "**", keyword.value) for keyword in node.keywords),
            ]
            for key, argument in given:
                slot = self.make("argument", scope.symbol, f"{key} of {callee}", argument)
                self.at[argument] = slot
                self.link(self.expr(argument, scope), slot, scope)
                self.link((slot,), point)
            return point
        self.callers.setdefault(function, set()).add(point)
        signature = self.project.functions[function].args
        named = [arg.name for arg, _ in parameters(self.project.functions[function])]
        positional = [arg.name for arg in [*signature.posonlyargs, *(signature.args or [])]]
        constructed = function.endswith(".__init__") and not bound
        if bound or constructed:
            positional = positional[1:]
        opaque: frozenset[Point] = frozenset()
        everything: frozenset[Point] = frozenset()
        if bound and named:
            self.bind(point, function, named[0], receiver, node.func, scope)
        for index, argument in enumerate(node.args):
            inputs = self.expr(argument, scope)
            everything |= inputs
            if isinstance(argument, nodes.Starred) or index >= len(positional):
                opaque |= inputs
            else:
                self.bind(point, function, positional[index], inputs, argument, scope)
        for keyword in node.keywords:
            inputs = self.expr(keyword.value, scope)
            everything |= inputs
            if keyword.arg in named:
                self.bind(point, function, keyword.arg, inputs, keyword.value, scope)
            else:
                opaque |= inputs
        if constructed:  # the new object carries what it was built from
            opaque |= everything
        else:
            self.graph.add_edge(self.returns(function), point, kind=RETURN)
        self.link(opaque, point, scope)
        return point

    def bind(self, call: Point, function: str, name: str, inputs, node, scope: Scope):
        argument = self.make("argument", scope.symbol, f"{name} of {function}", node)
        if argument not in self.bound.setdefault(call, []):
            self.bound[call].append(argument)
        self.link(inputs, argument, scope)
        parameter = self.parameter(function, name)
        if parameter:
            self.graph.add_edge(argument, parameter, kind=ARGUMENT, call=call)

    def target(self, node: nodes.Call) -> tuple[str, bool]:
        """The app function a call runs, and whether a receiver binds to its
        first parameter; ("", False) when unknown or external."""
        functions, classes = self.project.functions, self.project.classes
        resolved = self.project.resolve(node.func)
        if resolved in classes:
            initializer = self.method(resolved, "__init__")
            return (initializer, False) if initializer else ("", False)
        if resolved in functions:
            function = functions[resolved]
            bound = isinstance(node.func, nodes.Attribute) and isinstance(function.parent, nodes.ClassDef) and not self.staticmethod(function)
            return resolved, bound
        if isinstance(node.func, nodes.Attribute):
            for cls in self.classes_of(node.func.expr):
                method = self.method(cls, node.func.attrname)
                if method:
                    return method, not self.staticmethod(functions[method])
        return "", False

    @staticmethod
    def imported(expr) -> bool:
        """A name bound by an import (a module or an imported definition)."""
        if not isinstance(expr, nodes.Name):
            return False
        try:
            _, found = expr.lookup(expr.name)
        except Exception:
            return False
        return bool(found) and all(isinstance(item, (nodes.Import, nodes.ImportFrom)) for item in found)

    def method(self, cls: str, name: str) -> str:
        for owner in [cls, *sorted(self.project.ancestors(cls) - {cls})]:
            if f"{owner}.{name}" in self.project.functions:
                return f"{owner}.{name}"
        return ""

    def staticmethod(self, function) -> bool:
        decorators = function.decorators.nodes if function.decorators else ()
        return any(label(d) == "staticmethod" for d in decorators)

    def self_class(self, expr) -> str:
        """The class whose method ``self``/``cls`` refers to, if ``expr`` is it."""
        if isinstance(expr, nodes.Name) and expr.name in {"self", "cls"}:
            owner = expr.scope()
            while owner is not None and not isinstance(owner, FUNCTION):
                owner = owner.parent.scope() if owner.parent else None
            cls = owner.parent if owner is not None else None
            if isinstance(cls, nodes.ClassDef) and cls.qname() in self.project.classes:
                return cls.qname()
        return ""

    def classes_of(self, expr) -> list[str]:
        """App classes a value is known to hold: a parameter annotation, the
        class constructed in its single assignment, or the type server's answer
        when the attribute used on it names an app method."""
        known = self.annotated_classes(expr)
        if known or self.types is None:
            return known
        parent = expr.parent
        if not (isinstance(parent, nodes.Attribute) and parent.attrname in self.methods):
            return []
        return sorted(self.types.symbols(expr) & self.project.classes.keys())

    def annotated_classes(self, expr) -> list[str]:
        if not isinstance(expr, nodes.Name):
            return []
        try:
            _, found = expr.lookup(expr.name)
        except Exception:
            return []
        if len(found) != 1 or not isinstance(found[0], nodes.AssignName):
            return []
        definition = found[0]
        hint = None
        if isinstance(definition.parent, nodes.Arguments):
            arguments = definition.parent
            groups = (
                (arguments.posonlyargs, arguments.posonlyargs_annotations),
                (arguments.args or [], arguments.annotations),
                (arguments.kwonlyargs, arguments.kwonlyargs_annotations),
            )
            hint = next(
                (h for names, hints in groups for n, h in zip(names, hints, strict=False) if n is definition),
                None,
            )
        elif isinstance(definition.parent, nodes.Assign):
            value = unawait(definition.parent.value)
            hint = value.func if isinstance(value, nodes.Call) else None
        elif isinstance(definition.parent, nodes.AnnAssign):
            hint = definition.parent.annotation
        if hint is None:
            return []
        # Every class named in the hint: ``Grant``, ``Grant | None``, ``Optional[Grant]``.
        candidates = [hint, *hint.nodes_of_class((nodes.Name, nodes.Attribute))]
        return sorted({self.project.resolve(item) for item in candidates} & self.project.classes.keys())

    # Queries -----------------------------------------------------------------------

    def origins(self, start: Point, control: bool = True) -> set[Point]:
        """Everything ``start`` depends on: the backward slice. With
        ``control``, also the conditions deciding whether each part runs."""
        found: set[Point] = set()
        seen: set[tuple[Point, tuple[Point, ...]]] = set()
        pending: list[tuple[Point, tuple[Point, ...]]] = [(start, ())]
        while pending:
            point, stack = pending.pop()
            if (point, stack) in seen:
                continue
            seen.add((point, stack))
            found.add(point)
            for source, _, edge in self.graph.in_edges(point, data=True):
                kind = edge["kind"]
                if kind == DATA or (kind == CONTROL and control):
                    pending.append((source, stack))
                elif kind == RETURN:
                    if len(stack) < DEPTH and point not in stack:
                        pending.append((source, (*stack, point)))
                    else:  # too deep or recursive: the call depends on its arguments
                        pending.extend((arg, stack) for arg in self.arguments(point))
                elif kind == ARGUMENT:
                    if not stack:
                        pending.append((source, ()))
                    elif edge["call"] == stack[-1]:
                        pending.append((source, stack[:-1]))
        found.discard(start)
        return found

    def affects(self, start: Point, control: bool = True) -> set[Point]:
        """Everything that depends on ``start``: the forward slice."""
        found: set[Point] = set()
        seen: set[tuple[Point, tuple[Point, ...]]] = set()
        pending: list[tuple[Point, tuple[Point, ...]]] = [(start, ())]
        while pending:
            point, stack = pending.pop()
            if (point, stack) in seen:
                continue
            seen.add((point, stack))
            found.add(point)
            for _, target, edge in self.graph.out_edges(point, data=True):
                kind = edge["kind"]
                if kind == DATA or (kind == CONTROL and control):
                    pending.append((target, stack))
                elif kind == ARGUMENT:
                    if len(stack) < DEPTH and edge["call"] not in stack:
                        pending.append((target, (*stack, edge["call"])))
                    else:
                        pending.append((edge["call"], stack))
                elif kind == RETURN:
                    if not stack:
                        pending.append((target, ()))
                    elif target == stack[-1]:
                        pending.append((target, stack[:-1]))
        found.discard(start)
        return found

    def sources(self, start: Point) -> set[Point]:
        """The leaves of ``start``'s backward slice: parameters nothing passes,
        globals and fields built from constants, external symbols and calls.
        Conditions count, so a function returning one of several constants has
        the inputs of its conditions as sources."""
        return {point for point in self.origins(start) if not any(edge["kind"] != CONTROL for *_, edge in self.graph.in_edges(point, data=True))}

    def guards(self, start: Point, callers: bool = False) -> list[Point]:
        """The conditions deciding whether ``start`` runs, innermost first.
        With ``callers``, also those guarding every call to its function."""
        found: list[Point] = []
        pending, seen, entered = [start], {start}, set()
        while pending:
            point = pending.pop(0)
            for source, _, edge in self.graph.in_edges(point, data=True):
                if edge["kind"] == CONTROL and source not in seen:
                    seen.add(source)
                    found.append(source)
                    pending.append(source)
            if callers and point.symbol in self.callers and point.symbol not in entered:
                entered.add(point.symbol)
                for call in sorted(self.callers[point.symbol] - seen):
                    seen.add(call)
                    pending.append(call)
        return found

    def chain(self, source: Point, target: Point) -> list[Point]:
        """One dependence path from source to target (ignoring calling
        context), or [] when there is none."""
        try:
            return nx.shortest_path(self.graph, source, target)
        except nx.NetworkXNoPath, nx.NodeNotFound:
            return []

    def arguments(self, call: Point) -> list[Point]:
        """The argument points bound by one call to an app function."""
        return self.bound.get(call, [])

    def runs_app_function(self, call: Point) -> bool:
        return call.kind == "call" and call.name in self.project.functions

    def inputs(self, function: str) -> list[Point]:
        """What ``function``'s result depends on from outside its own body: its
        parameters, the globals, fields and symbols it reads, and the results
        of the app functions it calls. Unlike ``sources``, the slice stops at
        the function's boundary: where callers got their arguments, and how a
        model declares its columns, are not this function's inputs."""
        inside = set(self.within(function))
        end = self.returns(function)
        found: set[Point] = set()
        seen, pending = {end}, [end]
        while pending:
            point = pending.pop()
            for source in self.graph.predecessors(point):
                if source in seen:
                    continue
                seen.add(source)
                if source.kind == "parameter" and source.symbol == function:
                    if source.name not in {"self", "cls"}:
                        found.add(source)
                elif source in inside:
                    pending.append(source)
                elif source.kind in {"symbol", "global", "field", "return"}:
                    found.add(source)
        return sorted(found)

    def within(self, function: str, kind: str | None = None) -> list[Point]:
        """The points of one function (or module or class body)."""
        return [point for point in self.by_symbol.get(function, ()) if kind is None or point.kind == kind]

    @cached_property
    def by_symbol(self) -> dict[str, list[Point]]:
        grouped: dict[str, list[Point]] = {}
        for point in sorted(self.graph):
            if point.kind not in {"symbol", "global", "field"}:
                grouped.setdefault(point.symbol, []).append(point)
        return grouped

    @cached_property
    def size(self) -> dict[str, int]:
        return {
            "points": self.graph.number_of_nodes(),
            "edges": self.graph.number_of_edges(),
        }
