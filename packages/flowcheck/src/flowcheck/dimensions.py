"""Complexity dimensions: what a function costs to read, broken down by cause.

Configuring a telemetry SDK is inherently involved; that does not oblige the
code to be visually or structurally involved too. These measurements separate
the complexity of *how* a function represents its behaviour from the amount of
behaviour it has, each at the smallest scope where it exists, and each pointing
at the line responsible. They are not added into one score: a vector

    C(f) = (visual, structural, configurational, contextual, lifecycle, behavioural)

says *why* a function is hard, which one number cannot.

visual (expressions, annotations)
    depth         deepest nesting of composite expressions (calls, subscripts,
                  collections, lambdas, conditionals, comprehensions)
    width         most arguments to one call
    inline        executable behaviour embedded in an argument: a lambda,
                  conditional expression or comprehension inside a call
    annotation    deepest nesting of a type annotation
structural (statements)
    shape         structural execution complexity (structure.py)
configurational (the construction graph)
    constructions objects constructed (calls to classes)
    nesting       deepest construction inside a construction's arguments
    shared        locals passed to two or more constructions or calls
    global_writes process-wide state installed (``set_*`` functions of
                  imported modules)
contextual (lexical scope)
    captured      enclosing locals a nested function reads without receiving
    escaping      nested functions handed out of their definer (returned,
                  passed, stored), so they run where their context is invisible
    frontier      most values live at one statement (defined before, read at
                  or after), plus open try/with blocks: what a reader must hold
                  in mind at once there (loosely, liveness)
lifecycle (resource states)
    releases      cleanup calls (``shutdown``, ``close``, ``uninstrument``, ...)
    exposed       cleanup calls in one ``finally`` after the first: each runs
                  only if every earlier one returned (ExitStack runs them all)
behavioural (execution boundaries)
    deferred      code defined here that runs later: nested functions, lambdas
                  and generators handed to someone else
    roles         distinct responsibilities in one function: constructing,
                  installing global state, defining deferred behaviour,
                  owning a resource lifecycle

Adding a top-level function or binding arguments explicitly (``partial``)
costs nothing here: no dimension counts functions or statements.
"""

from dataclasses import asdict, dataclass, field

from astroid import nodes

from flowcheck import structure
from flowcheck.syntax import FUNCTION

COMPOSITE = (
    nodes.Call,
    nodes.Subscript,
    nodes.List,
    nodes.Tuple,
    nodes.Set,
    nodes.Dict,
    nodes.Lambda,
    nodes.IfExp,
    nodes.ListComp,
    nodes.SetComp,
    nodes.DictComp,
    nodes.GeneratorExp,
)
INLINE = (nodes.Lambda, nodes.IfExp, nodes.ListComp, nodes.SetComp, nodes.DictComp, nodes.GeneratorExp)
LOGIC = (nodes.IfExp, nodes.BoolOp, nodes.Compare, nodes.ListComp, nodes.SetComp, nodes.DictComp, nodes.GeneratorExp)
RELEASES = frozenset(
    {
        "shutdown",
        "close",
        "aclose",
        "uninstrument",
        "dispose",
        "stop",
        "disconnect",
        "release",
        "unregister",
        "unsubscribe",
        "terminate",
        "cancel",
    }
)
DIMENSIONS = {
    "visual": ("depth", "width", "inline", "annotation"),
    "structural": ("shape",),
    "configurational": ("constructions", "nesting", "shared", "global_writes"),
    "contextual": ("captured", "escaping", "frontier"),
    "lifecycle": ("releases", "exposed"),
    "behavioural": ("deferred", "roles"),
}


@dataclass
class Profile:
    function: str
    values: dict[str, int] = field(default_factory=dict)
    where: dict[str, int] = field(default_factory=dict)  # measurement -> line of its worst place
    detail: dict[str, list[str]] = field(default_factory=dict)

    def vector(self) -> dict[str, dict[str, int]]:
        return {dimension: {name: self.values[name] for name in names} for dimension, names in DIMENSIONS.items()}

    def to_dict(self) -> dict:
        return asdict(self) | {"vector": self.vector()}


def own(function, kind):
    """Nodes of ``kind`` in ``function`` itself, not in nested functions or
    classes (lambdas count as part of the function they appear in)."""
    for node in function.nodes_of_class(kind):
        if node is function:
            continue
        scope = node.parent
        while scope is not None and scope is not function and not isinstance(scope, (*FUNCTION, nodes.ClassDef)):
            scope = scope.parent
        if scope is function:
            yield node


def nested_functions(function) -> list:
    return list(own(function, FUNCTION))


def composite_depth(node) -> int:
    best = 0
    for child in node.get_children():
        if isinstance(child, (*FUNCTION, nodes.ClassDef)):
            continue
        best = max(best, composite_depth(child))
    return best + isinstance(node, COMPOSITE)


def annotation_depth(node) -> int:
    if node is None:
        return 0
    best = 0
    for child in node.get_children():
        best = max(best, annotation_depth(child))
    return best + isinstance(node, nodes.Subscript)


def is_construction(call) -> bool:
    func = call.func
    name = func.attrname if isinstance(func, nodes.Attribute) else func.name if isinstance(func, nodes.Name) else ""
    return bool(name) and name[0].isupper()


def is_imported_module(node) -> bool:
    if not isinstance(node, nodes.Name):
        return False
    _, definitions = node.lookup(node.name)
    return bool(definitions) and all(isinstance(d, (nodes.Import, nodes.ImportFrom)) for d in definitions)


def is_global_write(call) -> bool:
    func = call.func
    if isinstance(func, nodes.Attribute):
        return func.attrname.startswith("set_") and is_imported_module(func.expr)
    return isinstance(func, nodes.Name) and func.name.startswith("set_") and is_imported_module(func)


def release_call(statement) -> nodes.Call | None:
    value = statement.value if isinstance(statement, nodes.Expr) else None
    if isinstance(value, nodes.Await):
        value = value.value
    if isinstance(value, nodes.Call) and isinstance(value.func, nodes.Attribute) and value.func.attrname in RELEASES:
        return value
    return None


def captured(nested, definer) -> list[str]:
    """Names ``nested`` reads that are bound in ``definer``."""
    names = []
    for name in nested.nodes_of_class(nodes.Name):
        if name.name in names:
            continue
        _, definitions = name.lookup(name.name)
        if definitions and all(definition.scope() is definer for definition in definitions):
            if not any(isinstance(definition, FUNCTION) for definition in definitions):
                names.append(name.name)
    return names


def escapes(nested, definer) -> str:
    """How a nested function leaves its definer ("" when it does not)."""
    for name in own(definer, nodes.Name):
        if name.name != nested.name or any(ancestor is nested for ancestor in name.node_ancestors()):
            continue
        if isinstance(name.parent, nodes.Call) and name.parent.func is name:
            continue  # called in place
        for ancestor in name.node_ancestors():
            if isinstance(ancestor, nodes.Return):
                return "returned"
            if isinstance(ancestor, nodes.Call):
                return "passed to a call"
            if isinstance(ancestor, (nodes.Assign, nodes.AnnAssign)):
                return "stored"
            if ancestor is definer:
                break
    return ""


def frontier(function) -> tuple[int, int]:
    """(most live values plus open blocks at one statement, its line)."""
    statements = [
        node for node in own(function, nodes.NodeNG) if getattr(node, "is_statement", False) and not isinstance(node, (*FUNCTION, nodes.ClassDef))
    ]
    statements.sort(key=lambda s: (s.lineno or 0, s.col_offset or 0))
    defined: dict[str, int] = {}
    last_read: dict[str, int] = {}
    for arg in function.args.arguments or []:
        defined[arg.name] = function.lineno or 0
    for name in function.nodes_of_class(nodes.AssignName):
        if name.scope() is function:
            defined.setdefault(name.name, name.lineno or 0)
    for name in function.nodes_of_class(nodes.Name):
        line = name.lineno or 0
        last_read[name.name] = max(last_read.get(name.name, 0), line)
    outer = set(captured(function, function.parent.scope())) if isinstance(function.parent.scope(), FUNCTION) else set()
    best, at = 0, function.lineno or 0
    for statement in statements:
        line = statement.lineno or 0
        live = sum(1 for name, start in defined.items() if start < line <= last_read.get(name, 0))
        live += len(outer)
        blocks = sum(isinstance(a, (nodes.Try, nodes.With, nodes.AsyncWith)) for a in statement.node_ancestors() if structure.owner(a) is function)
        if live + blocks > best:
            best, at = live + blocks, line
    return best, at


def profile(name: str, function, shape: structure.Profile | None = None) -> Profile:
    found = Profile(name)
    values, where, detail = found.values, found.where, found.detail

    def worst(measurement, value, line):
        if value > values.get(measurement, -1):
            values[measurement], where[measurement] = value, line

    # Visual
    for measurement in ("depth", "width", "inline", "annotation"):
        values[measurement], where[measurement] = 0, function.lineno or 0
    for statement in own(function, (nodes.Assign, nodes.Expr, nodes.Return, nodes.AnnAssign, nodes.AugAssign)):
        worst("depth", composite_depth(statement), statement.lineno or 0)
    for call in own(function, nodes.Call):
        worst("width", len(call.args) + len(call.keywords or []), call.lineno or 0)
    inline = [
        node
        for node in own(function, INLINE)
        if any(isinstance(a, nodes.Call) for a in node.node_ancestors() if structure.owner(a) is function or a is function)
    ]
    inline = [node for node in inline if not any(isinstance(a, INLINE) for a in node.node_ancestors() if a in inline)]
    values["inline"] = len(inline)
    if inline:
        where["inline"] = inline[0].lineno or 0
        detail["inline"] = [f"{type(node).__name__.lower()} at line {node.lineno}" for node in inline]
    annotations = [function.returns, *(function.args.annotations or []), *(function.args.kwonlyargs_annotations or [])]
    values["annotation"] = max((annotation_depth(item) for item in annotations), default=0)

    # Structural
    shape = shape or structure.profile(function)
    values["shape"], where["shape"] = shape.score, shape.densest_line

    # Configurational
    calls = list(own(function, nodes.Call))
    constructions = [call for call in calls if is_construction(call)]
    values["constructions"] = len(constructions)
    values["nesting"], where["nesting"] = 0, function.lineno or 0
    for call in constructions:
        depth = sum(1 for a in call.node_ancestors() if isinstance(a, nodes.Call) and is_construction(a) and a in constructions)
        worst("nesting", depth, call.lineno or 0)
    uses: dict[str, set[int]] = {}
    for call in calls:
        for argument in [*call.args, *(keyword.value for keyword in call.keywords or [])]:
            if isinstance(argument, nodes.Name) and argument.name not in {"self", "cls"}:
                uses.setdefault(argument.name, set()).add(id(call))
    shared = sorted(name for name, used in uses.items() if len(used) >= 2)
    values["shared"] = len(shared)
    detail["shared"] = shared
    writes = [call for call in calls if is_global_write(call)]
    values["global_writes"] = len(writes)
    if writes:
        where["global_writes"] = writes[0].lineno or 0
        detail["global_writes"] = [call.func.as_string() for call in writes]

    # Contextual
    nested = nested_functions(function)
    values["captured"] = values["escaping"] = 0
    for inner in nested:
        names = captured(inner, function)
        how = escapes(inner, function)
        if len(names) > values["captured"]:
            values["captured"], where["captured"] = len(names), inner.lineno or 0
            detail["captured"] = [f"{inner.name}: {', '.join(names)}"]
        if how:
            values["escaping"] += 1
            where.setdefault("escaping", inner.lineno or 0)
            detail.setdefault("escaping", []).append(f"{inner.name} ({how})")
    values["frontier"], where["frontier"] = frontier(function)

    # Lifecycle
    releases = [statement for statement in own(function, (nodes.Expr,)) if release_call(statement)]
    values["releases"] = len(releases)
    values["exposed"], where["exposed"] = 0, function.lineno or 0
    for block in own(function, (nodes.Try,)):
        cleanup = [statement for statement in block.finalbody if release_call(statement)]
        if len(cleanup) - 1 > values["exposed"]:
            values["exposed"], where["exposed"] = len(cleanup) - 1, cleanup[0].lineno or 0
            detail["exposed"] = [statement.as_string() for statement in cleanup]

    # Behavioural
    lambdas = [node for node in own(function, nodes.Lambda) if isinstance(node.parent, (nodes.Call, nodes.Keyword))]
    deferred = [inner for inner in nested if escapes(inner, function)] + lambdas
    values["deferred"] = len(deferred)
    roles = []
    if constructions:
        roles.append("constructs objects")
    if writes:
        roles.append("installs process-wide state")
    if deferred:
        roles.append("defines behaviour that runs later")
    if releases:
        roles.append("owns a resource lifecycle")
    values["roles"] = len(roles)
    detail["roles"] = roles
    return found


def profiles(project) -> dict[str, Profile]:
    return {name: profile(name, function, project.facts.shape(function)) for name, function in project.functions.items()}
