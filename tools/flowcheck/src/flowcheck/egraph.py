"""Equality saturation over a function's expressions, and representational overhead.

An e-graph holds many equivalent forms of each expression at once: e-classes
of e-nodes, kept closed under congruence (equal children make equal parents).
Rewrite rules add equivalent forms until nothing changes (saturation) or a
budget runs out; extraction then picks the cheapest form of each class.

Only expressions whose meaning a rewrite cannot change are put in the graph:
constants, parameters, names assigned exactly once outside loops (replaced by
their value), module names, attribute reads, subscripts, tuples, comparisons,
``not``/``and``/``or``, conditional expressions, and calls to app functions the
side-effect analysis proves pure or to pure builtins (``PURE``). Every other
call, and every name assigned more than once, is an opaque leaf that equals
only itself. Rewrites (``rewrite``):

    (a, b, ...)[i]           -> the i-th item
    not not x                -> x                    (x a condition)
    not (a < b)              -> a >= b               (and ==/!=, <=/>, ...)
    x if c else x            -> x
    True if c else False     -> c                    (c a condition)
    x and x, x or x          -> x
    literal operations       -> their value
    f(args), f pure and ``return <expr>``  -> <expr> with the arguments

Cost: 1 per operation (call, attribute, subscript, tuple, comparison, boolean
or arithmetic operator, conditional, await, literal collection, comprehension,
f-string, lambda), 0 for names and constants. An opaque leaf costs what its
written form does, so written and extracted costs compare like with like.

    simpler form    an expression whose class holds a form at least
                    ``SIMPLER`` cheaper than the one written (FF-R7-002)
    overhead        the function's written cost minus the cost of its
                    cheapest DAG, where an equivalence class computed twice is
                    paid once: repeated and reducible computation together
                    (a minimum-description-length view: the extra length of
                    this description over the shortest one the rules find)
"""

from dataclasses import dataclass
from itertools import takewhile
from typing import Any

from astroid import nodes

from flowcheck.syntax import FUNCTION

PURE = frozenset(
    {
        "len",
        "str",
        "int",
        "float",
        "bool",
        "abs",
        "round",
        "min",
        "max",
        "sum",
        "sorted",
        "tuple",
        "frozenset",
        "isinstance",
        "issubclass",
        "type",
        "repr",
    }
)
NEGATE = {"<": ">=", ">=": "<", ">": "<=", "<=": ">", "==": "!=", "!=": "==", "is": "is not", "is not": "is", "in": "not in", "not in": "in"}
CONDITION = ("cmp:", "not", "and", "or", "call:isinstance", "call:issubclass", "const:True", "const:False")
SIMPLER = 2
ITERATIONS = 6
LIMIT = 4000  # e-nodes
INLINE = 2  # nested inlining depth


@dataclass(frozen=True)
class ENode:
    op: str
    children: tuple[int, ...] = ()


class EGraph:
    def __init__(self):
        self.parent: list[int] = []
        self.classes: dict[int, set[ENode]] = {}
        self.memo: dict[ENode, int] = {}
        self.weights: dict[str, int] = {}  # opaque leaf -> its written cost
        self.texts: dict[str, str] = {}  # opaque leaf -> its source

    def cost(self, node: ENode) -> int:
        if node.op.startswith("opaque:"):
            return self.weights.get(node.op, 0)
        return 0 if node.op.startswith(("const:", "name:")) else 1

    def find(self, cls: int) -> int:
        while self.parent[cls] != cls:
            self.parent[cls] = self.parent[self.parent[cls]]
            cls = self.parent[cls]
        return cls

    def canonical(self, node: ENode) -> ENode:
        return ENode(node.op, tuple(self.find(child) for child in node.children))

    def add(self, node: ENode) -> int:
        node = self.canonical(node)
        if node in self.memo:
            return self.find(self.memo[node])
        cls = len(self.parent)
        self.parent.append(cls)
        self.classes[cls] = {node}
        self.memo[node] = cls
        return cls

    def union(self, a: int, b: int) -> bool:
        a, b = self.find(a), self.find(b)
        if a == b:
            return False
        self.parent[b] = a
        self.classes[a] |= self.classes.pop(b)
        return True

    def rebuild(self) -> None:
        """Restore congruence: equal canonical e-nodes share one class."""
        changed = True
        while changed:
            changed = False
            memo: dict[ENode, int] = {}
            for cls, members in list(self.classes.items()):
                if cls not in self.classes:
                    continue
                self.classes[cls] = {self.canonical(node) for node in members}
                for node in self.classes[cls]:
                    other = memo.get(node)
                    if other is not None and self.find(other) != self.find(cls):
                        self.union(other, cls)
                        changed = True
                    memo[node] = self.find(cls)
            self.memo = memo

    def size(self) -> int:
        return sum(len(members) for members in self.classes.values())

    def nodes_of(self, cls: int) -> set[ENode]:
        return self.classes[self.find(cls)]

    def constant(self, cls: int):
        for node in self.nodes_of(cls):
            if node.op.startswith("const:"):
                return True, CONSTANTS[node.op]
        return False, None

    def is_condition(self, cls: int) -> bool:
        return any(node.op.startswith(CONDITION) for node in self.nodes_of(cls))


CONSTANTS: dict[str, Any] = {}


def const(value) -> ENode:
    op = f"const:{value!r}"
    CONSTANTS[op] = value
    return ENode(op)


class Function:
    """One function's expressions in an e-graph."""

    def __init__(self, project, function, pure):
        self.project = project
        self.function = function
        self.pure = pure  # qualified app function -> bool
        self.graph = EGraph()
        self.roots: list[tuple[nodes.NodeNG, int]] = []  # written expression, its class
        self.written = 0  # cost of every root as written
        self.single = self.single_assignments(function)
        self.values: dict[str, int] = {}
        self.build()
        self.saturate()

    # Building -----------------------------------------------------------------

    @staticmethod
    def single_assignments(function) -> set[str]:
        """Locals assigned exactly once, by a plain assignment outside loops:
        every read sees the same value."""
        counts: dict[str, int] = {}
        varying = set()
        for name in function.nodes_of_class(nodes.AssignName):
            if name.scope() is not function:
                continue
            counts[name.name] = counts.get(name.name, 0) + 1
            statement = name.statement()
            plain = isinstance(statement, nodes.Assign) and (
                name.parent is statement or (isinstance(name.parent, nodes.Tuple) and name.parent.parent is statement)
            )
            looped = any(isinstance(ancestor, (nodes.For, nodes.While)) for ancestor in takewhile(lambda a: a is not function, name.node_ancestors()))
            if not plain or looped:
                varying.add(name.name)
        return {name for name, count in counts.items() if count == 1 and name not in varying}

    def build(self) -> None:
        for statement in self.statements(self.function.body):
            if isinstance(statement, nodes.Assign) and len(statement.targets) == 1:
                cls = self.root(statement.value)
                self.bind(statement.targets[0], cls)
            elif isinstance(statement, nodes.Return) and statement.value is not None:
                self.root(statement.value)
            elif isinstance(statement, (nodes.If, nodes.While)):
                self.root(statement.test)
            elif isinstance(statement, nodes.Expr):
                self.root(statement.value)

    def statements(self, body):
        for statement in body:
            if isinstance(statement, (*FUNCTION, nodes.ClassDef)):
                continue
            yield statement
            for field in ("body", "orelse", "handlers", "finalbody"):
                inner = getattr(statement, field, None)
                if isinstance(inner, list):
                    yield from self.statements(inner)

    def root(self, expression) -> int:
        cls = self.term(expression, {}, 0)
        self.roots.append((expression, cls))
        self.written += written_cost(expression)
        return cls

    def bind(self, target, cls: int) -> None:
        if isinstance(target, nodes.AssignName) and target.name in self.single:
            self.values[target.name] = cls
        elif isinstance(target, nodes.Tuple):
            for index, item in enumerate(target.elts):
                self.bind(item, self.graph.add(ENode("sub", (cls, self.graph.add(const(index))))))

    def opaque(self, node) -> int:
        op = f"opaque:{id(node)}"
        self.graph.weights[op] = written_cost(node)
        self.graph.texts[op] = node.as_string()
        return self.graph.add(ENode(op))

    def term(self, node, env: dict[str, int], depth: int) -> int:
        add = self.graph.add
        if isinstance(node, nodes.Const):
            return add(const(node.value))
        if isinstance(node, nodes.Name):
            if node.name in env:
                return env[node.name]
            if node.name in self.values:
                return self.values[node.name]
            if node.name in self.single:
                return self.opaque(node)  # read before the assignment is built
            _, definitions = node.lookup(node.name)
            local = any(definition.scope() is self.function for definition in definitions)
            if local and not any(isinstance(d, nodes.AssignName) and d.parent is self.function.args for d in definitions):
                return self.opaque(node)  # reassigned local
            return add(ENode(f"name:{self.project.resolve(node) or node.name}"))
        if isinstance(node, nodes.Attribute):
            return add(ENode(f"attr:{node.attrname}", (self.term(node.expr, env, depth),)))
        if isinstance(node, nodes.Subscript):
            return add(ENode("sub", (self.term(node.value, env, depth), self.term(node.slice, env, depth))))
        if isinstance(node, nodes.Tuple):
            return add(ENode("tuple", tuple(self.term(item, env, depth) for item in node.elts)))
        if isinstance(node, nodes.Compare):
            if len(node.ops) != 1:
                return self.opaque(node)
            operator, right = node.ops[0]
            return add(ENode(f"cmp:{operator}", (self.term(node.left, env, depth), self.term(right, env, depth))))
        if isinstance(node, nodes.UnaryOp) and node.op == "not":
            return add(ENode("not", (self.term(node.operand, env, depth),)))
        if isinstance(node, nodes.BoolOp):
            return add(ENode(node.op, tuple(self.term(item, env, depth) for item in node.values)))
        if isinstance(node, nodes.IfExp):
            return add(ENode("ifexp", tuple(self.term(item, env, depth) for item in (node.test, node.body, node.orelse))))
        if isinstance(node, nodes.Call) and not node.keywords and not any(isinstance(arg, nodes.Starred) for arg in node.args):
            callee = self.project.resolve(node.func) if isinstance(node.func, (nodes.Name, nodes.Attribute)) else ""
            callee = callee.removeprefix("builtins.")
            if not callee and isinstance(node.func, nodes.Name) and node.func.name in PURE:
                callee = node.func.name
            if callee in PURE or (callee in self.project.functions and self.pure(callee)):
                arguments = tuple(self.term(arg, env, depth) for arg in node.args)
                cls = add(ENode(f"call:{callee}", arguments))
                self.inline(cls, callee, arguments, depth)
                return cls
        return self.opaque(node)

    def inline(self, cls: int, callee: str, arguments: tuple[int, ...], depth: int) -> None:
        """f(args) == f's returned expression, for a pure one-statement f."""
        function = self.project.functions.get(callee)
        if function is None or depth >= INLINE or isinstance(function.parent, nodes.ClassDef):
            return
        body = [item for item in function.body if not (isinstance(item, nodes.Expr) and isinstance(item.value, nodes.Const))]
        names = [arg.name for arg in function.args.args or []]
        if len(body) != 1 or not isinstance(body[0], nodes.Return) or body[0].value is None or len(names) != len(arguments):
            return
        if function.args.vararg or function.args.kwarg or function.args.kwonlyargs:
            return
        inlined = Inlined(self.project, function, self.pure, self.graph)
        self.graph.union(cls, inlined.term(body[0].value, dict(zip(names, arguments, strict=True)), depth + 1))

    # Saturation ---------------------------------------------------------------

    def saturate(self) -> None:
        graph = self.graph
        graph.rebuild()
        for _ in range(ITERATIONS):
            changed = False
            for cls in list(graph.classes):
                if cls not in graph.classes:
                    continue
                for node in list(graph.classes[cls]):
                    for equal in self.rewrite(node):
                        changed |= graph.union(cls, equal)
            graph.rebuild()
            if not changed or graph.size() > LIMIT:
                break

    def rewrite(self, node: ENode) -> list[int]:
        graph = self.graph
        found = []
        op, children = node.op, node.children
        if op == "sub" and len(children) == 2:
            known, index = graph.constant(children[1])
            if known and isinstance(index, int):
                for inner in graph.nodes_of(children[0]):
                    if inner.op == "tuple" and -len(inner.children) <= index < len(inner.children):
                        found.append(inner.children[index])
        elif op == "not":
            for inner in graph.nodes_of(children[0]):
                if inner.op == "not" and graph.is_condition(inner.children[0]):
                    found.append(inner.children[0])
                elif inner.op.startswith("cmp:"):
                    found.append(graph.add(ENode(f"cmp:{NEGATE[inner.op[4:]]}", inner.children)))
            known, value = graph.constant(children[0])
            if known:
                found.append(graph.add(const(not value)))
        elif op == "ifexp":
            test, body, orelse = children
            if graph.find(body) == graph.find(orelse):
                found.append(body)
            known, value = graph.constant(test)
            if known:
                found.append(body if value else orelse)
            if graph.constant(body) == (True, True) and graph.constant(orelse) == (True, False) and graph.is_condition(test):
                found.append(test)
        elif op in {"and", "or"}:
            if len({graph.find(child) for child in children}) == 1:
                found.append(children[0])
            constants = [graph.constant(child) for child in children]
            if all(known for known, _ in constants):
                values = [value for _, value in constants]
                found.append(graph.add(const(all(values) if op == "and" else any(values))))
        elif op.startswith("cmp:"):
            (left_known, left), (right_known, right) = (graph.constant(child) for child in children)
            if left_known and right_known:
                try:
                    found.append(graph.add(const(compare(op[4:], left, right))))
                except TypeError:
                    pass
        return found

    # Extraction ---------------------------------------------------------------

    def best(self) -> dict[int, tuple[int, ENode]]:
        graph = self.graph
        found: dict[int, tuple[int, ENode]] = {}
        changed = True
        while changed:
            changed = False
            for cls, members in graph.classes.items():
                for node in members:
                    parts = [found.get(graph.find(child)) for child in node.children]
                    if None in parts:
                        continue
                    total = graph.cost(node) + sum(part[0] for part in parts if part)
                    if cls not in found or total < found[cls][0]:
                        found[cls] = (total, node)
                        changed = True
        return found

    def render(self, cls: int, best, seen=frozenset()) -> str:
        cls = self.graph.find(cls)
        if cls in seen or cls not in best:
            return "..."
        node = best[cls][1]
        parts = [self.render(child, best, seen | {cls}) for child in node.children]
        op = node.op
        if op.startswith("const:"):
            return repr(CONSTANTS[op])
        if op.startswith("name:"):
            return op[5:].rsplit(".", 1)[-1]
        if op.startswith("opaque:"):
            return self.graph.texts.get(op, "...")
        if op.startswith("call:"):
            return f"{op[5:].rsplit('.', 1)[-1]}({', '.join(parts)})"
        if op.startswith("attr:"):
            return f"{parts[0]}.{op[5:]}"
        if op == "sub":
            return f"{parts[0]}[{parts[1]}]"
        if op == "tuple":
            return f"({', '.join(parts)}{',' if len(parts) == 1 else ''})"
        if op.startswith("cmp:"):
            return f"{parts[0]} {op[4:]} {parts[1]}"
        if op == "not":
            return f"not {parts[0]}"
        if op in {"and", "or"}:
            return f" {op} ".join(parts)
        if op == "ifexp":
            return f"{parts[1]} if {parts[0]} else {parts[2]}"
        return op

    def simpler(self) -> list[tuple[nodes.NodeNG, int, int, str]]:
        """Written expressions with a form at least SIMPLER cheaper:
        (expression, written cost, best cost, best form)."""
        best = self.best()
        found = []
        for expression, cls in self.roots:
            written = written_cost(expression)
            cheapest = best.get(self.graph.find(cls))
            if cheapest and written - cheapest[0] >= SIMPLER:
                found.append((expression, written, cheapest[0], self.render(cls, best)))
        return found

    def overhead(self) -> int:
        """Written cost minus the cost of the cheapest DAG over every root."""
        best = self.best()
        paid: set[int] = set()

        def pay(cls) -> int:
            cls = self.graph.find(cls)
            if cls in paid or cls not in best:
                return 0
            paid.add(cls)
            node = best[cls][1]
            return self.graph.cost(node) + sum(pay(child) for child in node.children)

        return max(self.written - sum(pay(cls) for _, cls in self.roots), 0)


class Inlined(Function):
    """A callee's returned expression, built into the caller's e-graph."""

    def __init__(self, project, function, pure, graph):
        self.project = project
        self.function = function
        self.pure = pure
        self.graph = graph
        self.single = set()
        self.values = {}


def compare(operator: str, left, right) -> bool:
    return {
        "<": lambda: left < right,
        "<=": lambda: left <= right,
        ">": lambda: left > right,
        ">=": lambda: left >= right,
        "==": lambda: left == right,
        "!=": lambda: left != right,
        "is": lambda: left is right,
        "is not": lambda: left is not right,
        "in": lambda: left in right,
        "not in": lambda: left not in right,
    }[operator]()


OPERATIONS = (
    nodes.Call,
    nodes.Attribute,
    nodes.Subscript,
    nodes.Tuple,
    nodes.Compare,
    nodes.BoolOp,
    nodes.UnaryOp,
    nodes.IfExp,
    nodes.BinOp,
    nodes.Await,
    nodes.Dict,
    nodes.List,
    nodes.Set,
    nodes.ListComp,
    nodes.SetComp,
    nodes.DictComp,
    nodes.GeneratorExp,
    nodes.JoinedStr,
    nodes.Lambda,
)


def written_cost(expression) -> int:
    """Operations in an expression as written (names and constants are free)."""
    return sum(1 for _ in expression.nodes_of_class(OPERATIONS))


def analyse(project, function, pure) -> Function:
    return Function(project, function, pure)
