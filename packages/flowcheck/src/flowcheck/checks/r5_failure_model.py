"""Failure callbacks checked against Litestar's behaviour with Z3 (failure_model.py).

Each callback Litestar runs for a raised exception is executed symbolically
for every exception class that reaches it, next to the status Litestar
actually responds with. Z3 then answers three questions, each with a
counterexample when the answer is yes:

* does a callback decide on a status that differs from the response's?
* is a server error left unlogged, or an expected outcome logged as a failure?
* is a branch taken by no exception that reaches the callback?

A callback using anything the evaluator does not model is skipped, never
guessed about.
"""

import z3
from astroid import nodes

from flowcheck.checks.r6_derivations import pipeline
from flowcheck.failure_model import FAILURE_LEVELS, Model, counterexample
from flowcheck.registry import hit, rule
from flowcheck.sites import ProjectSite
from flowcheck.structure import owner
from flowcheck.symbolic import as_int, as_z3

STATUS_DISAGREES = rule(
    "FF-R5-007",
    root_cause="R5",
    severity="warning",
    detection="A failure callback compares its own status for an exception with an HTTP status, and Z3 finds an exception for which that status differs from the one Litestar responds with",
    message="This callback decides on a different status than the response Litestar sends for the same exception.",
    suggestion="Derive the status once, from the same table the response uses, or let one callback both render and log the exception.",
)

FAILURE_LOGGING = rule(
    "FF-R5-008",
    root_cause="R5",
    severity="warning",
    detection="The exception logging hook leaves an exception whose response is a server error (5xx) unlogged, or logs one whose response is a client error at warning level or above, proven with Z3 over every modelled exception",
    message="The logging hook disagrees with the response: a server error is not logged, or an expected outcome is logged as a failure.",
    suggestion="Decide whether to log from the status the response carries: server errors log, client errors do not.",
)

UNREACHABLE_FAILURE_BRANCH = rule(
    "FF-R8-006",
    root_cause="R8",
    severity="warning",
    detection="A branch in a failure callback that no exception Litestar routes to it can take, proven with Z3 (status codes included)",
    message="No exception that reaches this callback takes this branch.",
    suggestion="Remove the branch: Litestar never routes an exception here that satisfies it.",
)

DISPATCHED_AGAIN = rule(
    "FF-R8-007",
    root_cause="R8",
    severity="warning",
    detection="A callback Litestar selects by the exception's class (an exception handler or problem-details converter) decides on the class again, through isinstance, an MRO walk or a class-keyed table, and returns different responses for the classes it receives",
    message="Litestar already chose this callback by the exception's class; it then repeats that dispatch itself to tell the classes apart.",
    suggestion="Register each class that needs its own response as its own key (Litestar picks the nearest class), or handle every exception in one handler that decides once; then drop the hand-written dispatch.",
)


def model(ctx) -> Model:
    return ctx.memo("failure-model", lambda: Model(ctx.project, pipeline(ctx)))


def analyses(ctx):
    return [analysis for analysis in model(ctx).analyses if analysis.complete]


def describe(value) -> str:
    return "its status_code" if isinstance(value, z3.ExprRef) and not z3.is_int_value(value) else str(value)


@STATUS_DISAGREES.check(ProjectSite)
def status_disagrees(_site, ctx):
    status = model(ctx).status
    for analysis in analyses(ctx):
        for key, records in analysis.trace.compares.items():
            node = analysis.trace.nodes[key]
            for cls, cond, value in records:
                response = analysis.responses.get(cls.qname) if cls else None
                if response is None:
                    continue
                example = counterexample(cls, status, cond, as_z3(value) != as_z3(response))
                if example:
                    yield hit(
                        node,
                        f"For {example}, {analysis.participant.function} decides on {describe(value)}",
                        f"Litestar responds with {describe(response)}",
                        symbol=analysis.participant.function,
                    )
                    break


@FAILURE_LOGGING.check(ProjectSite)
def failure_logging(_site, ctx):
    status = model(ctx).status
    for analysis in analyses(ctx):
        if analysis.participant.mechanism != "logging hook":
            continue
        silenced, noisy = [], []
        for cls in analysis.reached:
            outcomes = analysis.outcomes[cls.qname]
            logged = z3.Or(
                z3.BoolVal(False),
                *(outcome.cond for outcome in outcomes if any(level in FAILURE_LEVELS for level, _ in outcome.logs)),
            )
            server = as_int(analysis.responses[cls.qname]) >= 500
            if example := counterexample(cls, status, server, z3.Not(logged)):
                silenced.append(example)
            if example := counterexample(cls, status, z3.Not(server), logged):
                noisy.append(example)
        if not silenced and not noisy:
            continue
        evidence = []
        if silenced:
            evidence.append(f"Server errors not logged: {', '.join(silenced[:3])}{' ...' if len(silenced) > 3 else ''}")
        if noisy:
            evidence.append(f"Client errors logged as failures: {', '.join(noisy[:3])}{' ...' if len(noisy) > 3 else ''}")
        yield hit(ctx.project.functions[analysis.participant.function], *evidence)


@UNREACHABLE_FAILURE_BRANCH.check(ProjectSite)
def unreachable_failure_branch(_site, ctx):
    for analysis in analyses(ctx):
        function = ctx.project.functions[analysis.participant.function]
        reached = {key for key, records in analysis.trace.branches.items() if records}
        for statement in function.nodes_of_class(nodes.If):
            if owner(statement) is not function or not ({(id(statement), True), (id(statement), False)} & reached):
                continue  # in another function, or never reached at all
            for taken, block in ((True, statement.body), (False, statement.orelse)):
                if block and (id(statement), taken) not in reached:
                    yield hit(
                        statement.test if taken else block[0],
                        f"{len(analysis.reached)} exception classes reach {analysis.participant.function} (as the {analysis.participant.mechanism})",
                        f"None of them {'satisfies' if taken else 'fails'} `{statement.test.as_string()}`",
                        symbol=analysis.participant.function,
                    )


@DISPATCHED_AGAIN.check(ProjectSite)
def dispatched_again(_site, ctx):
    found = model(ctx)
    for analysis in analyses(ctx):
        if analysis.participant.mechanism not in {"handler", "problem map"}:
            continue
        responses = {cls.qname: analysis.responses[cls.qname] for cls in analysis.reached}
        concrete = {name: status for name, status in responses.items() if isinstance(status, int)}
        if len(set(concrete.values())) < 2:
            continue  # the decision does not change the response
        places = [(function, nodes_) for cls in analysis.reached for function, nodes_ in analysis.trace.decisions.get(cls.qname, {}).items()]
        if not places:
            continue
        function, decided = places[0]
        keys = sorted(str(key).rsplit(".", 1)[-1] for key, route in found.handlers.items() if route.function == analysis.participant.function)
        outcomes = ", ".join(
            f"{name.rsplit('.', 1)[-1]} {status}" for name, status in sorted(concrete.items(), key=lambda item: (item[1], item[0]))[:6]
        )
        yield hit(
            decided[0],
            f"Litestar routes {len(analysis.reached)} exception classes to {analysis.participant.function} by nearest class (registered for {', '.join(keys)})",
            f"{function} decides on the class again and returns {len(set(concrete.values()))} different statuses: {outcomes}",
            symbol=function.rsplit(".", 1)[-1],
        )
