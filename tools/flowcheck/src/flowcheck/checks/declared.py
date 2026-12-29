"""Rules declared in ``architecture.toml``, evaluated by ``flowcheck.constraints``.

Each ``[[rule]]`` becomes an ordinary registry rule with one check over the
whole project, so suppressions, per-folder overrides, the rules table and
editor quick fixes treat it like any other rule.
"""

from dataclasses import replace

from flowcheck import architecture as a
from flowcheck import constraints
from flowcheck.registry import rule
from flowcheck.sites import ProjectSite

DECLARED = constraints.load(a.DECLARED)


def register(spec: constraints.DeclaredRule) -> None:
    declared = rule(
        spec.id,
        root_cause=spec.root_cause,
        severity=spec.severity,
        detection=spec.detection,
        message=spec.message,
        suggestion=spec.suggestion,
    )

    @declared.check(ProjectSite)
    def evaluate(site, ctx):
        edges = ctx.memo("architecture_edges", lambda: constraints.edges(ctx.project))
        for item in spec.constraints:
            for found in constraints.evaluate(item, ctx.project, edges):
                # A constraint may word its findings more precisely than the rule.
                yield replace(
                    found,
                    message=item.message or found.message,
                    suggestion=item.suggestion or found.suggestion,
                )


for spec in DECLARED:
    register(spec)
