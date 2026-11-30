"""R4: I/O hidden behind transformation helpers."""

from astroid import nodes

from flowcheck import architecture as a
from flowcheck.registry import hit, rule
from flowcheck.sites import CallSite, FunctionSite
from flowcheck.syntax import body_call

HIDDEN_OPERATION = rule(
    "FF-R4-001",
    root_cause="R4",
    severity="warning",
    detection="A normalization, formatting, serialization or parsing helper discards a database/external-operation result, directly or through resolved local calls",
    message="A transformation helper hides an operation whose result is unused.",
    suggestion="Make I/O explicit in the owning workflow; remove an unused read after checking its purpose.",
)


def unused_result(function, statement) -> bool:
    if isinstance(statement, nodes.Expr):
        return True
    if isinstance(statement, nodes.Assign) and len(statement.targets) == 1:
        target = statement.targets[0]
        return isinstance(target, nodes.AssignName) and not any(
            item.name == target.name and (item.lineno or 0) > (statement.lineno or 0)
            for item in function.nodes_of_class(nodes.Name)
        )
    return False


@HIDDEN_OPERATION.check(FunctionSite)
def hidden_operation(function, ctx):
    # Only an operation whose result is discarded, including through a known
    # local call chain, is reported.
    if not function.node.name.startswith(a.TRANSFORMATION_PREFIXES):
        return
    project = ctx.project
    for statement in function.node.body:
        call = body_call(statement)
        if call is None or not unused_result(function.node, statement):
            continue
        target = project.resolve(call.func)
        chain = (
            (function.name, target)
            if project.operation(call)
            else project.operation_chain(target)
        )
        if chain:
            yield hit(call, " -> ".join(chain))


HIDDEN_STATE = rule(
    "FF-R4-002",
    root_cause="R4",
    severity="warning",
    detection="A function reads an input from interpreter or thread state (the active exception, the current frame, thread-locals, a copied context) instead of receiving it",
    message="This input comes from hidden interpreter state, not from the caller.",
    suggestion="Receive it as a parameter. When the framework fixes the signature (Litestar's exception logging hook gets no exception), suppress this with that reason.",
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


@HIDDEN_STATE.check(CallSite)
def hidden_state(call, ctx):
    if call.target in INTERPRETER_STATE:
        yield hit(
            call.node,
            f"{call.target}() returns {INTERPRETER_STATE[call.target]}",
            f"{call.function.name} depends on the context it is called in",
        )
