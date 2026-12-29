"""Deterministic, FlowForm-specific static analysis."""

# Importing the rule modules registers every rule with the registry, so any
# use of flowcheck sees the complete rule set.
from flowcheck import checks, policy, providers  # noqa: F401
