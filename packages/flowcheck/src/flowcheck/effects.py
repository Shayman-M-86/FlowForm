"""Which functions are provably free of side effects.

A function is *pure* when calling it can do nothing but compute its return
value: it only binds local names, branches, loops and returns, and every call
it makes is to another pure function or a known pure builtin. Anything the
analysis cannot prove -- an unresolved call, a method call on an unknown
value, a raise or assert (raising is an effect: validators rely on it),
await, try/with, imports, writes to attributes or items, global or nonlocal
state, nested definitions, decorators, generators -- makes the function count
as having effects. The analysis errs towards "has effects", so a check built
on ``is_pure`` only fires when nothing could be lost.

    if ctx.effects.is_pure(call.target) and result_discarded(call.node):
        ...
"""

from astroid import nodes
from astroid.const import Context

from flowcheck import vocabulary as v
from flowcheck.syntax import FUNCTION

# Nodes whose presence means "may have an effect".
EFFECTFUL = (
    nodes.Raise,
    nodes.Assert,
    nodes.Try,
    nodes.With,
    nodes.AsyncWith,
    nodes.AsyncFor,
    nodes.Await,
    nodes.Yield,
    nodes.YieldFrom,
    nodes.Global,
    nodes.Nonlocal,
    nodes.Delete,
    nodes.Import,
    nodes.ImportFrom,
    nodes.AssignAttr,
    nodes.DelAttr,
    nodes.DelName,
    nodes.Lambda,
    nodes.ClassDef,
    *FUNCTION,
)


class Effects:
    def __init__(self, project):
        self.project = project
        self._pure: dict[str, bool] = {}

    def is_pure(self, symbol: str) -> bool:
        """True only when calling ``symbol`` provably has no side effects."""
        if symbol in v.PURE_FUNCTIONS:
            return True
        if symbol not in self._pure:
            self._pure[symbol] = False  # recursion counts as an effect
            function = self.project.functions.get(symbol)
            self._pure[symbol] = function is not None and self._body_is_pure(function)
        return self._pure[symbol]

    def _body_is_pure(self, function) -> bool:
        if function.decorators or function.is_generator():
            return False
        for statement in function.body:
            # A docstring or other bare constant is the only allowed expression
            # statement; any other one exists for its effect.
            if isinstance(statement, nodes.Expr) and not isinstance(
                statement.value, nodes.Const
            ):
                return False
            for node in statement.nodes_of_class(nodes.NodeNG):
                if isinstance(node, EFFECTFUL):
                    return False
                if isinstance(node, nodes.Subscript) and node.ctx != Context.Load:
                    return False  # item assignment or deletion
                if isinstance(node, nodes.Expr) and not isinstance(
                    node.value, nodes.Const
                ):
                    return False
                if isinstance(node, nodes.Call) and not self.is_pure(
                    self.project.resolve(node.func)
                ):
                    return False
        return True


def result_discarded(call: nodes.Call) -> bool:
    """True when ``call``'s result (or its awaited result) is thrown away."""
    parent = call.parent
    if isinstance(parent, nodes.Await):
        parent = parent.parent
    return isinstance(parent, nodes.Expr)
