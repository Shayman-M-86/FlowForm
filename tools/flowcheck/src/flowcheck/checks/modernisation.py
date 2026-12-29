"""M: modern Python 3.14 that Ruff does not check.

Mandatory modernisation with an established Ruff detector is Ruff's job (the
UP, DTZ, SIM, RET, B and FURB selections in pyproject.toml). These rules cover
what Ruff's catalogue leaves out, verified against Ruff 0.17 with every rule
and preview enabled:

    FF-M-001  warning     `from __future__ import annotations` (3.14 defers
                          annotations itself, PEP 649/749)
    FF-M-101  suggestion  an if/elif chain on one subject: `match`
    FF-M-102  suggestion  dataclass options: slots, frozen, kw_only
    FF-M-103  suggestion  asyncio.gather / wait_for: TaskGroup / timeout
    FF-M-104  suggestion  manual slicing into chunks: itertools.batched
    FF-M-105  suggestion  a method annotated as returning its own class: Self

A suggestion is listed by `flowcheck suggest`, never by `check`, and carries a
confidence (high, medium, low): how sure FlowCheck is that the alternative
fits, separately from whether it found the pattern.
"""

from astroid import nodes

from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite, ModuleSite

FUTURE_ANNOTATIONS = rule(
    "FF-M-001",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="warning",
    detection="A module imports `annotations` from `__future__`, which Python 3.14 makes unnecessary: annotations are evaluated lazily by default (PEP 649, PEP 749)",
    message="This future import is obsolete on Python 3.14.",
    suggestion="Remove `from __future__ import annotations`; forward references work without it.",
)

MATCH_OPPORTUNITY = rule(
    "FF-M-101",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="suggestion",
    detection="An if/elif chain of three or more mutually exclusive branches that each compare the same subject: against literals or constants (value patterns) or with isinstance (class patterns)",
    message="This conditional chain could be a `match` statement.",
    suggestion="Consider `match <subject>:` with one `case` per branch (and `case _:` for the else). Behavioural equivalence is not verified: check that the subject is evaluated once and has no side effects.",
)

DATACLASS_OPTIONS = rule(
    "FF-M-102",
    root_cause=None,
    severity="suggestion",
    detection="A dataclass without `slots=True`, without `frozen=True` although no code assigns its fields after construction, or with five or more fields and no `kw_only=True`",
    message="This dataclass could declare options that state how it is used.",
    suggestion="Consider the options listed: slots=True saves memory and catches typos in attribute names; frozen=True makes instances immutable (use copy.replace to change one); kw_only=True makes call sites name every field.",
)

STRUCTURED_CONCURRENCY = rule(
    "FF-M-103",
    root_cause=None,
    severity="suggestion",
    detection="`asyncio.gather` (consider `asyncio.TaskGroup`) or `asyncio.wait_for` (consider `async with asyncio.timeout(...)`)",
    message="Structured concurrency could replace this call.",
    suggestion="A TaskGroup cancels the other tasks when one fails and raises every failure as an ExceptionGroup; asyncio.timeout bounds a whole block. Check how failures should propagate before switching.",
)

MANUAL_BATCHING = rule(
    "FF-M-104",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="suggestion",
    detection="A loop over `range(0, len(items), size)` slicing `items[start:start + size]`",
    message="This loop splits a sequence into chunks by hand.",
    suggestion="Use `itertools.batched(items, size)` (Python 3.12+; `strict=True` if the last chunk must be full).",
)

SELF_RETURN = rule(
    "FF-M-105",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="suggestion",
    detection="A method (not a staticmethod) annotated as returning its own class by name",
    message="This method's return type could be `Self`.",
    suggestion="Annotate the return as `typing.Self`, so subclasses get their own type back.",
)


# FF-M-001 ---------------------------------------------------------------------------


@FUTURE_ANNOTATIONS.check(ModuleSite)
def future_annotations(site, ctx):
    for node in site.node.body:
        if isinstance(node, nodes.ImportFrom) and node.modname == "__future__" and any(name == "annotations" for name, _ in node.names):
            yield hit(node, f"{site.path} imports annotations from __future__", "Python 3.14 evaluates annotations lazily without it")


# FF-M-101 ---------------------------------------------------------------------------


def chain(statement) -> tuple[list, bool]:
    """The tests of an if/elif chain, and whether it ends in an else."""
    tests = [statement.test]
    current = statement
    while len(current.orelse) == 1 and isinstance(current.orelse[0], nodes.If):
        current = current.orelse[0]
        tests.append(current.test)
    return tests, bool(current.orelse)


def is_elif(statement) -> bool:
    parent = statement.parent
    return isinstance(parent, nodes.If) and parent.orelse == [statement]


def constant(node) -> bool:
    """A literal, or a dotted constant such as ``Color.RED`` (a value pattern)."""
    if isinstance(node, nodes.Const):
        return True
    return isinstance(node, nodes.Attribute) and isinstance(node.expr, (nodes.Name, nodes.Attribute))


def compared(test) -> tuple[str, str] | None:
    """(subject, pattern kind) when a test compares one subject."""
    if isinstance(test, nodes.Compare) and len(test.ops) == 1:
        operator, right = test.ops[0]
        if operator == "==" and constant(right) and not constant(test.left):
            return test.left.as_string(), "value"
        if operator == "==" and constant(test.left) and not constant(right):
            return right.as_string(), "value"
        if operator == "in" and isinstance(right, (nodes.Tuple, nodes.List, nodes.Set)) and all(constant(item) for item in right.elts):
            return test.left.as_string(), "value"
    if isinstance(test, nodes.Call) and isinstance(test.func, nodes.Name) and test.func.name == "isinstance" and len(test.args) == 2:
        return test.args[0].as_string(), "class"
    if isinstance(test, nodes.BoolOp) and test.op == "or":
        parts = [compared(value) for value in test.values]
        if all(parts) and len({part[0] for part in parts if part}) == 1:
            return parts[0]
    return None


@MATCH_OPPORTUNITY.check(FunctionSite)
def match_opportunity(site, ctx):
    for statement in site.node.nodes_of_class(nodes.If):
        if is_elif(statement) or statement.scope() is not site.node:
            continue
        tests, has_else = chain(statement)
        if len(tests) < 3:
            continue
        found = [compared(test) for test in tests]
        if not all(found):
            continue
        subjects = {item[0] for item in found if item}
        if len(subjects) != 1:
            continue
        subject = subjects.pop()
        kinds = {item[1] for item in found if item}
        simple = "." not in subject and "(" not in subject
        confidence = "high" if simple and kinds == {"value"} else "medium"
        if "(" in subject:
            confidence = "low"  # a call: evaluated once per test today, once by match
        patterns = "class patterns" if kinds == {"class"} else "value patterns" if kinds == {"value"} else "value and class patterns"
        yield hit(
            statement,
            f"{len(tests)} mutually exclusive branches compare `{subject}` ({patterns}){' and end in an else' if has_else else ''}",
            f"Lines {statement.lineno}-{statement.tolineno}",
            confidence=confidence,
        )


# FF-M-102 ---------------------------------------------------------------------------


def dataclass_decorator(cls, project):
    for decorator in cls.decorators.nodes if cls.decorators else ():
        target = decorator.func if isinstance(decorator, nodes.Call) else decorator
        if project.resolve(target) in {"dataclasses.dataclass", "dataclass"}:
            return decorator
    return None


def fields(cls) -> list[str]:
    return [item.target.name for item in cls.body if isinstance(item, nodes.AnnAssign) and isinstance(item.target, nodes.AssignName)]


def assigned_after_construction(project, names: set[str], cls) -> bool:
    for tree in project.modules.values():
        for node in tree.nodes_of_class(nodes.AssignAttr):
            if node.attrname not in names:
                continue
            function = node.scope()
            if function.name in {"__init__", "__post_init__"} and function.parent is cls:
                continue
            return True
    return False


@DATACLASS_OPTIONS.check(ModuleSite)
def dataclass_options(site, ctx):
    project = ctx.project
    for cls in site.node.nodes_of_class(nodes.ClassDef):
        decorator = dataclass_decorator(cls, project)
        if decorator is None:
            continue
        given = {keyword.arg: keyword.value for keyword in decorator.keywords or []} if isinstance(decorator, nodes.Call) else {}
        names = fields(cls)
        missing = []
        if "slots" not in given:
            missing.append("slots=True")
        if "frozen" not in given and names and not assigned_after_construction(project, set(names), cls):
            missing.append("frozen=True (no code assigns its fields after construction)")
        if "kw_only" not in given and len(names) >= 5:
            missing.append(f"kw_only=True ({len(names)} fields)")
        if missing:
            yield hit(cls, f"@dataclass on {cls.name} could add: {'; '.join(missing)}", confidence="medium" if len(missing) > 1 else "low")


# FF-M-103 ---------------------------------------------------------------------------

CONCURRENCY = {
    "asyncio.gather": ("asyncio.TaskGroup", "medium"),
    "asyncio.wait_for": ("async with asyncio.timeout(...)", "medium"),
}


@STRUCTURED_CONCURRENCY.check(FunctionSite)
def structured_concurrency(site, ctx):
    for call in ctx.project.calls[site.name]:
        target = ctx.project.resolve(call.func)
        if target in CONCURRENCY:
            alternative, confidence = CONCURRENCY[target]
            yield hit(call, f"{target}(...) at line {call.lineno}", f"Consider {alternative}", confidence=confidence)


# FF-M-104 ---------------------------------------------------------------------------


def chunked_range(loop) -> tuple[str, str] | None:
    """(sequence, size) for ``for i in range(0, len(seq), size)``."""
    iterator = loop.iter
    if not (isinstance(iterator, nodes.Call) and isinstance(iterator.func, nodes.Name) and iterator.func.name == "range" and len(iterator.args) == 3):
        return None
    start, stop, step = iterator.args
    if not (isinstance(start, nodes.Const) and start.value == 0):
        return None
    if not (isinstance(stop, nodes.Call) and isinstance(stop.func, nodes.Name) and stop.func.name == "len" and len(stop.args) == 1):
        return None
    return stop.args[0].as_string(), step.as_string()


@MANUAL_BATCHING.check(FunctionSite)
def manual_batching(site, ctx):
    for loop in site.node.nodes_of_class(nodes.For):
        found = chunked_range(loop)
        if found is None or not isinstance(loop.target, nodes.AssignName):
            continue
        sequence, size = found
        index = loop.target.name
        for item in loop.nodes_of_class(nodes.Subscript):
            part = item.slice
            if (
                item.value.as_string() == sequence
                and isinstance(part, nodes.Slice)
                and part.lower is not None
                and part.lower.as_string() == index
                and part.upper is not None
                and part.upper.as_string().replace(" ", "") in {f"{index}+{size}", f"{size}+{index}"}
            ):
                yield hit(
                    loop,
                    f"`for {index} in range(0, len({sequence}), {size})` slices `{item.as_string()}`",
                    f"itertools.batched({sequence}, {size})",
                    confidence="high",
                )
                break


# FF-M-105 ---------------------------------------------------------------------------


@SELF_RETURN.check(FunctionSite)
def self_return(site, ctx):
    function = site.node
    cls = function.parent
    if not isinstance(cls, nodes.ClassDef) or function.returns is None:
        return
    decorators = {item.as_string() for item in function.decorators.nodes} if function.decorators else set()
    if "staticmethod" in decorators:
        return
    annotation = function.returns
    named = annotation.value if isinstance(annotation, nodes.Const) and isinstance(annotation.value, str) else annotation.as_string()
    if named == cls.name:
        yield hit(
            annotation,
            f"{cls.name}.{function.name} is annotated as returning {cls.name}",
            "A subclass calling it would be typed as the base class",
            confidence="high",
        )
