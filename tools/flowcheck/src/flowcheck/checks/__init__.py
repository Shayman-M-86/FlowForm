"""Every flowcheck rule, grouped by root cause.

Importing this package registers all rules. To add a rule, declare it with
``registry.rule(...)`` in the module for its root cause and attach checks with
``@RULE.check(<subject>)``; see the package README.
"""

from flowcheck.checks import (  # noqa: F401
    conventions,
    declared,
    modernisation,
    r1_abstraction,
    r2_lifecycle,
    r3_boundaries,
    r3_shape,
    r4_hidden_io,
    r5_failure_model,
    r5_validation,
    r6_derivations,
    r6_r9_reads,
    r7_conversions,
    r8_unnecessary,
    representation,
    structure_rules,
    system_rules,
)
