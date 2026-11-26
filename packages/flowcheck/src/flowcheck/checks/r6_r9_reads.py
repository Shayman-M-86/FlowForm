"""R6 repeated retrieval and R9 consolidation candidates.

FF-R6-001's primary check consumes semantic read facts across calls. Both
rules also have a straight-line structural scan for code the semantic model
does not reach: unknown calls, branches, assignments to inputs, writes,
refreshes and transaction boundaries invalidate remembered work. This
deliberately sacrifices recall.
"""

from dataclasses import dataclass, field

from astroid import nodes

from flowcheck import architecture as a
from flowcheck.checks.support import event_hit
from flowcheck.registry import hit, rule
from flowcheck.semantic.model import EventKind
from flowcheck.sites import FunctionSite
from flowcheck.syntax import FUNCTION, body_call, call_arguments

REPEATED_READ = rule(
    "FF-R6-001",
    root_cause="R6",
    severity="warning",
    detection="Equivalent repository retrieval repeats while its earlier result remains available, including across calls",
    message="Previously retrieved data remains available across the resolved execution path.",
    suggestion="Reuse the available result when transaction and freshness requirements permit it.",
)
CONSOLIDATION = rule(
    "FF-R9-001",
    root_cause="R9",
    severity="warning",
    detection="At least three distinct adjacent repository reads use the same simple inputs, suggesting possible query consolidation",
    message="Several independent reads may allow query consolidation.",
    suggestion="Investigate a repository query returning the required data together; do not share an AsyncSession between concurrent tasks.",
)


@REPEATED_READ.check(EventKind.READ)
def repeated_read(events, ctx):
    if all(event.previous is not None for event in events):
        yield event_hit(
            events[0],
            *(f"Earlier read: {event.previous.source.describe()}" for event in events),
        )


# Straight-line structural scan ----------------------------------------------------


@dataclass
class StraightLine:
    repeats: list[tuple[nodes.Call, nodes.Call]] = field(default_factory=list)
    sequences: list[list[nodes.Call]] = field(default_factory=list)


def is_read(project, call) -> bool:
    name = (
        getattr(call.func, "attrname", "") or project.resolve(call.func).split(".")[-1]
    )
    return project.operation(call) == "database" and (
        name in a.STRUCTURAL_READ_NAMES or name.startswith(a.READ_PREFIXES)
    )


def simple_read(call) -> bool:
    # Repeating a nested call or a mutable expression is not equivalent work.
    return all(
        isinstance(arg, (nodes.Name, nodes.Const)) for arg in call_arguments(call)
    )


def missing_result_guard(statement, read_results) -> bool:
    """``if result is None: raise ...`` exits only the failing path.

    On the continuing path it neither mutates inputs nor invalidates the
    retrieved value, so a later repeated read remains visible.
    """
    return (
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
    )


def scan(project, function) -> StraightLine:
    found = StraightLine()

    def block(statements):
        reads: dict[str, nodes.Call] = {}
        read_results: set[str] = set()
        sequence: list[nodes.Call] = []

        def finish_sequence():
            if len(sequence) >= 3:
                found.sequences.append(list(sequence))
            sequence.clear()

        for statement in statements:
            if missing_result_guard(statement, read_results):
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
                    found.repeats.append((call, reads[key]))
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
                # Consolidation needs equivalent stable inputs and no
                # dependency on previous query results.
                signature = tuple(arg.as_string() for arg in call.args)
                if (
                    sequence
                    and tuple(arg.as_string() for arg in sequence[0].args) != signature
                ):
                    finish_sequence()
                if all(previous.as_string() != key for previous in sequence):
                    sequence.append(call)
                continue
            finish_sequence()
            reads.clear()
            read_results.clear()
            # Visit separate blocks independently, never merge branch state.
            for name in ("body", "orelse", "finalbody"):
                child = getattr(statement, name, None)
                if child and not isinstance(statement, (*FUNCTION, nodes.ClassDef)):
                    block(child)
            for handler in getattr(statement, "handlers", ()):
                block(handler.body)
        finish_sequence()

    block(function.body)
    return found


def straight_line(ctx, function: FunctionSite) -> StraightLine:
    return ctx.memo(
        ("straight_line", function.name), lambda: scan(ctx.project, function.node)
    )


@REPEATED_READ.check(FunctionSite, fallback=True)
def repeated_straight_line_read(function, ctx):
    for call, earlier in straight_line(ctx, function).repeats:
        yield hit(
            call,
            f"Earlier read at line {earlier.lineno}: {call.as_string()}",
            "No intervening unknown call, mutation or control-flow boundary.",
            message="Potentially repeated database retrieval in the same straight-line operation.",
            suggestion="Reuse the earlier result if snapshot and freshness requirements permit it.",
        )


@CONSOLIDATION.check(FunctionSite)
def consolidation(function, ctx):
    for sequence in straight_line(ctx, function).sequences:
        yield hit(sequence[0], *(call.as_string() for call in sequence))
