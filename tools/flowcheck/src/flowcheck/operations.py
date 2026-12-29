"""The operation model: what each call site and statement *does*.

Roslyn gives analyzers ``IOperation``: an abstract account of what code does,
so a rule asks "is this a database write?" instead of matching syntax. This is
FlowCheck's equivalent. Every call in the application, and the statements that
carry meaning on their own, become one ``Operation``:

    read          reads a database or external service
    write         changes a database or external service
    validation    checks input and fails when it does not hold
                  (``model_validate``; ``if <condition>: raise``; ``assert``)
    delegation    a call that is all its function does: ``return f(args)``
    acquire       takes a resource that must be given back (an HTTP client, a
                  session, a connection, ``open``; every ``with`` item)
    release       gives a resource back (``close``, ``aclose``, ``shutdown``, ...)
    global_state  changes process-wide state (``set_*`` of an imported module,
                  assignment through ``global``)
    dispatch      decides by an object's class (``isinstance``, ``type``)
    hidden_input  reads interpreter or thread state instead of an argument
                  (``sys.exception()``, ``inspect.currentframe()``, ...)
    conversion    changes a value's representation (``model_dump``,
                  ``json.loads``, ``str``, ``list``, ...)
    compute       a call to an app function with no side effects
    call          any other call

``resource`` says what a read, write, acquire or release concerns:
``database``, ``external`` or ``""``. Rules share one classification
(``ctx.operations``), and ``flowcheck query operations TARGET`` lists it.
"""

from dataclasses import dataclass
from functools import cached_property, lru_cache

from astroid import nodes
from astroid.util import safe_infer
from sqlglot import exp, parse
from sqlglot.errors import SqlglotError

from flowcheck import architecture as a
from flowcheck import vocabulary as v
from flowcheck.syntax import FUNCTION

KINDS = (
    "read",
    "write",
    "validation",
    "delegation",
    "acquire",
    "release",
    "global_state",
    "dispatch",
    "hidden_input",
    "conversion",
    "compute",
    "call",
)

# Calls whose result depends on where and when they run, not on their arguments.
INTERPRETER_STATE = {
    "sys.exception": "the exception currently being handled",
    "sys.exc_info": "the exception currently being handled",
    "sys.last_exc": "the last unhandled exception",
    "sys._getframe": "the calling stack frame",
    "inspect.currentframe": "the calling stack frame",
    "inspect.stack": "the calling stack",
    "threading.local": "thread-local storage",
    "threading.current_thread": "the running thread",
    "contextvars.copy_context": "the current context variables",
}
RELEASES = frozenset(
    {"close", "aclose", "shutdown", "uninstrument", "dispose", "stop", "disconnect", "release", "unregister", "unsubscribe", "terminate"}
)
ACQUIRE_METHODS = frozenset({"begin", "connect", "acquire", "start_session"})
ACQUIRE_CALLS = frozenset({"builtins.open", "open"}) | v.HTTP_CLIENTS | v.ENGINE_FACTORIES
DATABASE_WRITES = frozenset({"add", "add_all", "delete", "merge", "flush", "commit", "rollback", "refresh", "bulk_save_objects"})
WRITE_PREFIXES = ("create", "add", "update", "delete", "remove", "save", "insert", "set", "upsert", "store", "revoke", "grant", "assign")
STATEMENT_WRITES = frozenset({"insert", "update", "delete"})
HTTP_WRITES = frozenset({"post", "put", "patch", "delete", "send"})
VALIDATORS = frozenset({"model_validate", "model_validate_json", "model_validate_strings", "validate_python", "validate_json", "validate"})
CONVERSION_METHODS = frozenset({"model_dump", "model_dump_json", "dict", "json", "to_dict", "as_dict", "isoformat", "decode", "encode"})
CONVERSION_CALLS = frozenset(
    {
        "str",
        "int",
        "float",
        "bool",
        "list",
        "tuple",
        "set",
        "frozenset",
        "dict",
        "bytes",
        "json.dumps",
        "json.loads",
        "msgspec.json.decode",
        "msgspec.json.encode",
    }
)
DISPATCH_CALLS = frozenset({"isinstance", "issubclass", "builtins.isinstance", "builtins.issubclass"})


@dataclass(frozen=True)
class Operation:
    kind: str  # one of KINDS
    node: nodes.NodeNG  # the call, or the statement for statement-level operations
    function: str  # the qualified function (or module) it belongs to
    target: str = ""  # the resolved callee, when there is one
    resource: str = ""  # database, external, or ""
    detail: str = ""

    @property
    def line(self) -> int:
        return self.node.lineno or 0

    @property
    def receiver(self) -> str:
        """The local name a method is called on (``client`` in ``client.aclose()``)."""
        if isinstance(self.node, nodes.Call) and isinstance(self.node.func, nodes.Attribute) and isinstance(self.node.func.expr, nodes.Name):
            return self.node.func.expr.name
        return ""

    def describe(self) -> str:
        what = self.kind.replace("_", " ")
        on = f" ({self.resource})" if self.resource else ""
        text = self.detail or (self.node.as_string() if not isinstance(self.node, nodes.If) else f"if {self.node.test.as_string()}")
        return f"{what}{on}: {text}"


def owner(node, module: str) -> str:
    scope = node.parent
    while scope is not None and not isinstance(scope, (*FUNCTION, nodes.ClassDef, nodes.Module)):
        scope = scope.parent
    if isinstance(scope, FUNCTION):
        return scope.qname()
    return module


def statement_parts(project, statement, depth: int = 2):
    """The nodes a database statement is built from: the expression itself,
    the values of the local and module-level names it uses (``inserted =
    insert(T)...cte()`` executed as ``select(facts, inserted)``; a shared
    ``COLUMNS`` tuple), including typed assignments and imports. Follow the
    returned expressions of app builders, ``depth`` calls deep: an unused
    expression or nested function does not become part of the executed SQL."""
    pending, seen = [(statement, depth)], {}
    while pending:
        node, remaining = pending.pop()
        if seen.get(id(node), -1) >= remaining:
            continue
        seen[id(node)] = remaining
        yield node
        for expression in node.nodes_of_class((nodes.Name, nodes.Attribute)):
            resolved = project.resolve(expression)
            if isinstance(expression, nodes.Name):
                _, definitions = expression.lookup(expression.name)
            else:
                definitions = []
            if not definitions or isinstance(definitions[0], (nodes.Import, nodes.ImportFrom)):
                module, _, name = resolved.rpartition(".")
                tree = project.modules.get(module)
                definitions = tree.locals.get(name, []) if tree is not None else []
            if len(definitions) == 1 and isinstance(definitions[0], nodes.AssignName):
                definition = definitions[0]
                assignment = definition.parent
                if (
                    isinstance(assignment, (nodes.Assign, nodes.AnnAssign))
                    and assignment.value is not None
                    and isinstance(definition.scope(), (*FUNCTION, nodes.Module))
                ):
                    pending.append((assignment.value, remaining))
            builder = project.functions.get(resolved)
            if builder is not None and remaining and isinstance(expression.parent, nodes.Call) and expression.parent.func is expression:
                pending.extend((returned.value, remaining - 1) for returned in project.own_nodes(builder, nodes.Return) if returned.value is not None)


def writes_with(project, node) -> list:
    """The insert/update/delete calls in ``node`` (itself included)."""
    found = []
    for call in [node, *node.nodes_of_class(nodes.Call)]:
        if isinstance(call, nodes.Call) and isinstance(call.func, (nodes.Name, nodes.Attribute)):
            resolved = project.resolve(call.func) or call.func.as_string()
            if resolved.rsplit(".", 1)[-1] in STATEMENT_WRITES:
                found.append(call)
    return found


def method_name(call) -> str:
    return call.func.attrname if isinstance(call.func, nodes.Attribute) else ""


@lru_cache(maxsize=1024)
def postgres_tables(query: str) -> tuple[frozenset[str], frozenset[str]]:
    """Read and write targets for static PostgreSQL, excluding CTE aliases."""
    reads, writes = set(), set()
    try:
        statements = parse(query, dialect="postgres")
    except SqlglotError:
        return frozenset(), frozenset()
    for statement in statements:
        if statement is None:
            continue
        aliases = {cte.alias for cte in statement.find_all(exp.CTE)}
        for table in statement.find_all(exp.Table):
            if not table.name or (not table.db and table.name in aliases):
                continue
            target_node = table.parent if isinstance(table.parent, exp.Schema) else table
            parent = target_node.parent
            target = isinstance(parent, (exp.Insert, exp.Delete, exp.Update, exp.Merge)) and parent.this is target_node
            (writes if target else reads).add(table.name)
    return frozenset(reads), frozenset(writes)


def postgres_statements(project, call):
    """Read static SQL only. Never treat bound data or a dynamic SQL fragment as a query."""
    if method_name(call) not in v.POSTGRES_QUERIES:
        return
    statement = call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "query"), None)
    if statement is None:
        return
    for part in statement_parts(project, statement):
        if isinstance(part, nodes.Const) and isinstance(part.value, str):
            yield part.value
        elif isinstance(part, (nodes.BinOp, nodes.JoinedStr)):
            # SQL can be assembled from shared fragments. Only follow expressions
            # with one statically known value, without executing application code.
            inferred = safe_infer(part)
            if isinstance(inferred, nodes.Const) and isinstance(inferred.value, str):
                yield inferred.value


def query_tables(project, call) -> tuple[set[str], set[str]]:
    reads, writes = set(), set()
    for text in postgres_statements(project, call):
        selected, modified = postgres_tables(text)
        reads.update(selected)
        writes.update(modified)
    return reads, writes


class Operations:
    """Every operation in the application, classified once."""

    def __init__(self, project, effects=None):
        self.project = project
        self.effects = effects

    @cached_property
    def by_function(self) -> dict[str, list[Operation]]:
        grouped: dict[str, list[Operation]] = {}
        for module, tree in self.project.modules.items():
            for node in tree.nodes_of_class((nodes.Call, nodes.If, nodes.Assert, nodes.With, nodes.AsyncWith, nodes.Global)):
                for found in self.classify(node, module):
                    grouped.setdefault(found.function, []).append(found)
        for found in grouped.values():
            found.sort(key=lambda item: (item.line, item.node.col_offset or 0))
        return grouped

    @cached_property
    def by_node(self) -> dict[int, Operation]:
        return {id(item.node): item for items in self.by_function.values() for item in items if isinstance(item.node, nodes.Call)}

    def of(self, function: str, kind: str | None = None) -> list[Operation]:
        return [item for item in self.by_function.get(function, []) if kind is None or item.kind == kind]

    def at(self, call) -> Operation | None:
        return self.by_node.get(id(call))

    # Classification -------------------------------------------------------------

    def classify(self, node, module: str):
        function = owner(node, module)
        if isinstance(node, nodes.Call):
            yield self.call(node, function)
        elif isinstance(node, nodes.If):
            if node.body and isinstance(node.body[-1], nodes.Raise) and len(node.body) <= 2:
                yield Operation("validation", node, function, detail=f"if {node.test.as_string()}: raise")
        elif isinstance(node, nodes.Assert):
            yield Operation("validation", node, function, detail=f"assert {node.test.as_string()}")
        elif isinstance(node, (nodes.With, nodes.AsyncWith)):
            for item, _ in node.items:
                target = self.project.resolve(item.func) if isinstance(item, nodes.Call) else ""
                resource = self.resource_of(item) if isinstance(item, nodes.Call) else ""
                yield Operation("acquire", node, function, target, resource, f"with {item.as_string()} (released on exit)")
        elif isinstance(node, nodes.Global):
            yield Operation("global_state", node, function, detail=f"global {', '.join(node.names)}")

    def call(self, call, function: str) -> Operation:
        project = self.project
        target = project.resolve(call.func) if isinstance(call.func, (nodes.Name, nodes.Attribute)) else ""
        name = method_name(call) or target.rsplit(".", 1)[-1]
        if target in INTERPRETER_STATE:
            return Operation("hidden_input", call, function, target, detail=f"{target}() returns {INTERPRETER_STATE[target]}")
        if self.global_write(call):
            return Operation("global_state", call, function, target)
        if target in DISPATCH_CALLS or (isinstance(call.func, nodes.Name) and call.func.name in {"isinstance", "issubclass"}):
            return Operation("dispatch", call, function, target or call.func.as_string())
        if isinstance(call.func, nodes.Name) and call.func.name == "type" and len(call.args) == 1 and decides_by_type(call):
            return Operation("dispatch", call, function, "type")
        if method_name(call) in RELEASES:
            return Operation("release", call, function, target, self.resource_of(call))
        if target in ACQUIRE_CALLS or method_name(call) in ACQUIRE_METHODS:
            if isinstance(call.parent, (nodes.With, nodes.AsyncWith)):
                # A `with` item: the statement's own acquire operation covers it.
                return Operation("call", call, function, target, self.resource_of(call))
            return Operation("acquire", call, function, target, self.resource_of(call))
        resource = self.resource_of(call)
        if resource == "database" and name == "transaction":
            return Operation("call", call, function, target)
        if resource:
            return Operation(self.io_kind(call, name, resource), call, function, target, resource)
        if name in VALIDATORS:
            return Operation("validation", call, function, target)
        if (
            name in CONVERSION_METHODS
            and method_name(call)
            or target in CONVERSION_CALLS
            or (isinstance(call.func, nodes.Name) and call.func.name in CONVERSION_CALLS)
        ):
            return Operation("conversion", call, function, target or name)
        if target in project.functions:
            if self.delegates(call, function):
                return Operation("delegation", call, function, target)
            if self.effects is not None and self.effects.is_pure(target):
                return Operation("compute", call, function, target)
        return Operation("call", call, function, target)

    def resource_of(self, call) -> str:
        target = self.project.resolve(call.func) if isinstance(call.func, (nodes.Name, nodes.Attribute)) else ""
        if target in v.HTTP_CLIENTS:
            return "external"
        if target in v.ENGINE_FACTORIES:
            return "database"
        return self.project.operation(call) or ""

    def io_kind(self, call, name: str, resource: str) -> str:
        if resource == "database":
            if name in v.POSTGRES_QUERIES:
                reads, writes = query_tables(self.project, call)
                if reads or writes:
                    return "write" if writes else "read"
            if name in DATABASE_WRITES or name.startswith(WRITE_PREFIXES):
                return "write"
            # session.execute / scalar / scalars(<statement>): the statement
            # decides, wherever its insert/update/delete sits in the builder
            # chain (``insert(T).values(...).returning(...)``, ``pg_insert``).
            if any(self.modifies(argument) for argument in call.args):
                return "write"
            return "read"
        return "write" if name in HTTP_WRITES or name.startswith(WRITE_PREFIXES) else "read"

    def modifies(self, statement) -> bool:
        return any(writes_with(self.project, part) for part in statement_parts(self.project, statement))

    def global_write(self, call) -> bool:
        func = call.func
        name = func.attrname if isinstance(func, nodes.Attribute) else func.name if isinstance(func, nodes.Name) else ""
        if not name.startswith("set_"):
            return False
        base = func.expr if isinstance(func, nodes.Attribute) else func
        if not isinstance(base, nodes.Name):
            return False
        _, definitions = base.lookup(base.name)
        return bool(definitions) and all(isinstance(d, (nodes.Import, nodes.ImportFrom)) for d in definitions)

    def delegates(self, call, function: str) -> bool:
        """``call`` is the whole of ``function``: ``return f(...)``."""
        node = self.project.functions.get(function)
        if node is None:
            return False
        body = [item for item in node.body if not (isinstance(item, nodes.Expr) and isinstance(item.value, nodes.Const))]
        if len(body) != 1 or not isinstance(body[0], nodes.Return):
            return False
        value = body[0].value
        if isinstance(value, nodes.Await):
            value = value.value
        return value is call


def decides_by_type(call) -> bool:
    """``type(x)`` used to choose: compared, used as a key or walked through
    ``__mro__`` (not ``type(x).__name__`` for a message)."""
    parent = call.parent
    if isinstance(parent, nodes.Compare):
        return True
    if isinstance(parent, nodes.Subscript) and parent.slice is call:
        return True
    return isinstance(parent, nodes.Attribute) and parent.attrname == "__mro__"


def is_database_read(operation: Operation | None) -> bool:
    """A read of the database through a read-named call (``get``, ``find``,
    ``fetch``, ``load``, ``select``, ``scalar(s)`` or a read prefix)."""
    if operation is None or operation.kind != "read" or operation.resource != "database":
        return False
    name = method_name(operation.node) or operation.target.rsplit(".", 1)[-1]
    return name in a.STRUCTURAL_READ_NAMES or name.startswith(a.READ_PREFIXES)
