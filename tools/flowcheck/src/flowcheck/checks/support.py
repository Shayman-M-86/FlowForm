"""Helpers for writing checks."""

from flowcheck.registry import Hit


def event_hit(event, *evidence: str, **overrides) -> Hit:
    """Report at a semantic event; its execution trace is appended as evidence."""
    return Hit(
        event.node,
        tuple(dict.fromkeys([*evidence, *event.trace])),
        location=event.source,
        **overrides,
    )
