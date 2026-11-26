"""Registry of call models: how library and framework calls behave.

A call model replaces interpretation of code flowcheck cannot or should not
read (third-party libraries, framework objects). Models are registered with a
decorator and dispatched in a fixed order:

1. ``@CALLS.symbol(...)``   exact resolved callee symbols
2. ``@CALLS.prefix(...)``   callee symbol prefixes
3. ``@CALLS.method(...)``   a method on a receiver with a known object kind
4. ``@CALLS.calling(kind)`` calling an object of a known kind (a factory)

A model returns the call's result ``Value``, or ``None`` to decline so the
next matching model (and finally ordinary interpretation) is tried. Models
record neutral facts with ``call.record(EventKind...)``; they never decide
whether something is a violation.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from astroid import nodes

from flowcheck.semantic.model import UNKNOWN, EventKind, Facts, Frame, State, Value

if TYPE_CHECKING:
    from flowcheck.semantic.execution import Execution


@dataclass
class Call:
    """One modeled call site, with helpers for building results."""

    e: "Execution"
    target: Value
    args: list[Value]
    kwargs: dict[str, Value]
    node: nodes.NodeNG
    state: State
    frame: Frame

    @property
    def symbol(self) -> str:
        return self.target.symbol

    @property
    def lifetime(self) -> str:
        return self.frame.context.lifetime

    def fresh(self, type_name="", kind="data", **options) -> Value:
        return self.e.fresh(
            self.state, self.node, self.frame, type_name, kind, **options
        )

    def object(self, kind: str, **options) -> Value:
        """A fresh object of the callee's type holding the call's arguments."""
        return self.fresh(
            self.symbol,
            kind,
            fields={
                **{f"arg{index}": value for index, value in enumerate(self.args)},
                **self.kwargs,
            },
            **options,
        )

    def record(self, kind: EventKind, args=None, **options):
        self.e.record(
            kind,
            self.symbol,
            self.args if args is None else args,
            self.node,
            self.state,
            self.frame,
            **options,
        )

    def fields(self, value: Value) -> dict[str, Value]:
        return self.e.fields(value, self.state)

    def facts(self, value: Value) -> Facts:
        return self.e.facts(value, self.state)

    def arg(self, index: int, name: str, default=UNKNOWN) -> Value:
        if index < len(self.args):
            return self.args[index]
        return self.kwargs.get(name, default)


@dataclass(frozen=True)
class MethodModel:
    methods: frozenset[str]
    kinds: frozenset[str]
    when: Callable | None
    handler: Callable


@dataclass
class CallModels:
    symbols: dict[str, Callable] = field(default_factory=dict)
    prefixes: list[tuple[tuple[str, ...], Callable]] = field(default_factory=list)
    methods: list[MethodModel] = field(default_factory=list)
    callables: list[tuple[str, Callable]] = field(default_factory=list)

    def symbol(self, *symbols: str):
        def register(handler):
            for name in symbols:
                if name in self.symbols:
                    raise ValueError(f"Call model for {name} is declared twice")
                self.symbols[name] = handler
            return handler

        return register

    def prefix(self, *prefixes: str):
        def register(handler):
            self.prefixes.append((prefixes, handler))
            return handler

        return register

    def method(self, *methods: str, kinds=(), when=None):
        """``handler(call, receiver, facts, method)``; empty ``methods`` = any."""

        def register(handler):
            self.methods.append(
                MethodModel(frozenset(methods), frozenset(kinds), when, handler)
            )
            return handler

        return register

    def calling(self, kind: str):
        """``handler(call, facts)`` when an object of ``kind`` is called."""

        def register(handler):
            self.callables.append((kind, handler))
            return handler

        return register

    def model(self, call: Call) -> Value | None:
        symbol = call.symbol
        handler = self.symbols.get(symbol)
        if handler and (result := handler(call)) is not None:
            return result
        for prefixes, handler in self.prefixes:
            if symbol.startswith(prefixes) and (result := handler(call)) is not None:
                return result
        if call.target.receiver:
            receiver = call.target.receiver
            facts = call.facts(receiver)
            method = symbol.rsplit(".", 1)[-1]
            for model in self.methods:
                if model.methods and method not in model.methods:
                    continue
                if model.kinds and not model.kinds & set(facts.kinds):
                    continue
                if model.when and not model.when(call, facts):
                    continue
                result = model.handler(call, receiver, facts, method)
                if result is not None:
                    return result
        if call.target.refs and not call.target.symbol:
            facts = call.facts(call.target)
            for kind, handler in self.callables:
                if kind in facts.kinds and (result := handler(call, facts)) is not None:
                    return result
        return None


CALLS = CallModels()
