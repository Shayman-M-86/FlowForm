"""Complexity guards: stacked execution mechanisms, measurements over their
limits, and hotspots high in many measurements at once (hotspots.py).

All units warn for independent signals or substantial excess;
modest excess in one related group remains advisory in the measurements.
Each actionable spot is reported once, as a hotspot or an over-limit finding."""

from astroid import nodes

from flowcheck import explain, structure
from flowcheck.registry import hit, rule
from flowcheck.sites import FunctionSite, ModuleSite, ProjectSite

STACKED = 4  # distinct mechanisms on one nesting path

STACKED_MECHANISMS = rule(
    "FF-C-001",
    inputs=("source",),
    scope="file",
    root_cause=None,
    severity="warning",
    detection=f"A function nests {STACKED} or more different execution mechanisms (loop, try, with, async with, branch, match) on one path",
    message="Several different execution mechanisms are stacked around this code.",
    suggestion="Move a layer out: a helper that owns one mechanism (the retry loop, the transaction, the error translation), or a context manager combining them. If every layer is required, suppress with the reason.",
)


@STACKED_MECHANISMS.check(FunctionSite)
def stacked_mechanisms(site, ctx):
    shape = ctx.shape(site.node)
    if shape.path_kinds < STACKED:
        return
    innermost = next(node for node in site.node.nodes_of_class(tuple(structure.KIND)) if node.lineno == shape.densest_line)
    yield hit(
        innermost,
        f"One path nests {' -> '.join(shape.densest)}",
        f"{shape.contexts} context managers active at once, {shape.exceptions} exception "
        f"constructs, {shape.suspensions} suspension points around {shape.operations} operations",
    )


FUNCTION_HOTSPOT = rule(
    "FF-C-002",
    root_cause=None,
    severity="warning",
    detection="A function over in several independent signals: decisions, structure, coupling, delegation cost, fan-in, inputs or size (3 by default; related measurements count once, see `flowcheck hotspots`)",
    message="This function is a hotspot: it is high in several measurements at once.",
    suggestion="Simplify the causes shown by the measurements. Extract a cohesive operation when its substance or reuse justifies the extra call; do not split checks merely to lower local scores.",
)

FILE_HOTSPOT = rule(
    "FF-C-003",
    root_cause=None,
    severity="warning",
    detection="A file over in several independent signals: complexity, structure, functions, coupling, consumers or syntax tokens (3 by default; import measurements count once)",
    message="This file is a hotspot: it is high in several measurements at once.",
    suggestion="Split it by responsibility, or move code nearer to its consumers. `flowcheck hotspots` shows every measurement.",
)


FUNCTION_OVER_LIMIT = rule(
    "FF-C-004",
    root_cause=None,
    severity="warning",
    detection="A function with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-002 reports those)",
    message="This function is over its limit in some measurements.",
    suggestion="Simplify the operation or its dependencies; keep cohesive work together. Review helper substance and reuse before extracting code. Adjust an inherent limit under [tool.flowcheck.hotspots] or suppress with the reason.",
)

FILE_OVER_LIMIT = rule(
    "FF-C-005",
    root_cause=None,
    severity="warning",
    detection="A file with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-003 reports those)",
    message="This file is over its limit in some measurements.",
    suggestion="Simplify the causes shown by the measurements; split by responsibility when warranted. Keep cohesive transactions and guards together. Adjust an inherent limit under [tool.flowcheck.hotspots] or suppress with the reason.",
)

BEHAVIOUR_HOTSPOT = rule(
    "FF-C-006",
    root_cause=None,
    severity="warning",
    detection="A behaviour (a route, a lifespan, handling a raised exception) over in several independent signals: implementation decisions and paths, navigation, delegation cost, written tables, domains, framework mechanisms, exception dispatch and wiring (3 by default)",
    message="This behaviour is a hotspot: following it means holding many pieces at once, even though each piece is small.",
    suggestion="Give each operation a clear entry point and simplify its implementation decisions and hand-offs. Retain helpers with substantial work or reuse; avoid distributing isolated checks across more functions.",
)

BEHAVIOUR_OVER_LIMIT = rule(
    "FF-C-007",
    root_cause=None,
    severity="warning",
    detection="A behaviour with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-006 reports those)",
    message="This behaviour is over its limit in some measurements.",
    suggestion="Simplify the operation's decisions or calls across boundaries. Private helper decisions remain part of the workload; extraction should improve understanding through substance or reuse.",
)

CLASS_HOTSPOT = rule(
    "FF-C-011",
    root_cause=None,
    severity="warning",
    detection="A class at or over its limit in several categories at once: inheritance depth, class coupling, methods, syntax tokens (3 by default)",
    message="This class is a hotspot: it is high in several measurements at once.",
    suggestion="Split it along the categories it is over. `flowcheck query metrics <class>` shows every measurement.",
)

CLASS_OVER_LIMIT = rule(
    "FF-C-012",
    root_cause=None,
    severity="warning",
    detection="A class with two independent over-limit signals or a measurement at least 1.5 times its limit, but fewer signals than make it a hotspot (FF-C-011 reports those)",
    message="This class is over its limit in some measurements.",
    suggestion="Bring the measurement back under its limit, raise it under [tool.flowcheck.hotspots.classes], or suppress with the reason.",
)


def graded(ctx) -> dict:
    return ctx.hotspots


def evidence(row: dict, limits: dict) -> list[str]:
    found = []
    for name in row["over"]:
        detail = row.get("explanations", {}).get(name)
        found.append(f"{name} {row['metrics'][name]} (limit {limits[name]})" + (f": {detail}" if detail else ""))
    region = row.get("region")
    if region and region["share"] < 1:
        found.append(
            f"Most concentrated: lines {region['start']}-{region['end']} "
            f"({region['statements']} statements, {round(region['share'] * 100)}% of the weight)"
        )
    return found


def advice(row: dict, actions: dict) -> str:
    """What to do about each measurement over its limit, then the way out."""
    steps = [f"{name}: {actions[name]}" for name in row["over"] if name in actions]
    return "; ".join(steps) + ". If the measurement is inherent, raise its limit under [tool.flowcheck.hotspots] or suppress with the reason."


@FUNCTION_HOTSPOT.check(FunctionSite)
def function_hotspot(site, ctx):
    table = graded(ctx)
    row = table["functions"][site.name]
    if row["hotspot"]:
        yield hit(site.node, *evidence(row, table["limits"]["functions"]), suggestion=advice(row, explain.FUNCTION_ADVICE))


@FILE_HOTSPOT.check(ModuleSite)
def file_hotspot(site, ctx):
    table = graded(ctx)
    row = table["files"].get(site.path)
    if row and row["hotspot"]:
        yield hit(site.node, *evidence(row, table["limits"]["files"]), suggestion=advice(row, explain.FILE_ADVICE))


@FUNCTION_OVER_LIMIT.check(FunctionSite)
def function_over_limit(site, ctx):
    table = graded(ctx)
    row = table["functions"][site.name]
    if row["actionable"] and not row["hotspot"]:
        yield hit(site.node, *evidence(row, table["limits"]["functions"]), suggestion=advice(row, explain.FUNCTION_ADVICE))


@FILE_OVER_LIMIT.check(ModuleSite)
def file_over_limit(site, ctx):
    table = graded(ctx)
    row = table["files"].get(site.path)
    if row and row["actionable"] and not row["hotspot"]:
        yield hit(site.node, *evidence(row, table["limits"]["files"]), suggestion=advice(row, explain.FILE_ADVICE))


def behaviour_evidence(name: str, row: dict, limits: dict) -> list[str]:
    found = [f"{name}: " + ", ".join(f"{metric} {row['metrics'][metric]} (limit {limits[metric]})" for metric in row["over"])]
    if "function_score" in row["over"]:
        found.append(
            f"{row['metrics']['functions']} functions reached; score = {row['boundary_count']} entry points + {row['nesting_penalty']} deeper delegation layers"
        )
    if row.get("decisions_detail") and "decisions" in row["over"]:
        found.append(
            f"{row['decided'].rsplit('.', 1)[-1]}'s class is decided {len(row['decisions_detail'])} times: " + "; ".join(row["decisions_detail"])
        )
    if row.get("paths_detail") and "paths" in row["over"]:
        found.append("Ways through the operation's implementation: " + ", ".join(row["paths_detail"]))
    if "delegation" in row["over"]:
        found.append(
            "Helper reading cost decreases with executable body tokens, meaningful steps and reuse; identifier spelling, layout and docstrings add no substance"
        )
    if row.get("indirection_detail") and "indirection" in row["over"]:
        found.append("Longest working chain across boundaries: " + " -> ".join(row["indirection_detail"]))
    if row.get("writes_detail") and "writes" in row["over"]:
        found.append("Writes " + ", ".join(row["writes_detail"]))
    if row.get("domains_detail") and "domains" in row["over"]:
        found.append("Reaches " + ", ".join(row["domains_detail"]) + " (shared layers listed, not counted)")
    if row.get("shared"):
        found.append("Shared middleware and guards, measured in their own rows: " + ", ".join(explain.label(name) for name in row["shared"]))
    if row.get("setup_detail") and "setup" in row["over"]:
        found.append("Wired up by " + ", ".join(row["setup_detail"]))
    return found


@BEHAVIOUR_HOTSPOT.check(ProjectSite)
def behaviour_hotspot(_site, ctx):
    table = graded(ctx)
    for name, row in table["behaviours"].items():
        if row["hotspot"]:
            yield hit(row["anchor"], *behaviour_evidence(name, row, table["limits"]["behaviours"]), anchor=f"{name}: {', '.join(row['over'])}")


@BEHAVIOUR_OVER_LIMIT.check(ProjectSite)
def behaviour_over_limit(_site, ctx):
    table = graded(ctx)
    for name, row in table["behaviours"].items():
        if row["actionable"] and not row["hotspot"]:
            yield hit(row["anchor"], *behaviour_evidence(name, row, table["limits"]["behaviours"]), anchor=f"{name}: {', '.join(row['over'])}")


def classes_in(site, ctx):
    table = graded(ctx)
    for node in site.node.nodes_of_class(nodes.ClassDef):
        row = table["classes"].get(node.qname())
        if row and row["over"]:
            yield node, row, table


@CLASS_HOTSPOT.check(ModuleSite)
def class_hotspot(site, ctx):
    for node, row, table in classes_in(site, ctx):
        if row["hotspot"]:
            yield hit(node, *evidence(row, table["limits"]["classes"]), suggestion=advice(row, explain.CLASS_ADVICE))


@CLASS_OVER_LIMIT.check(ModuleSite)
def class_over_limit(site, ctx):
    for node, row, table in classes_in(site, ctx):
        if row["actionable"] and not row["hotspot"]:
            yield hit(node, *evidence(row, table["limits"]["classes"]), suggestion=advice(row, explain.CLASS_ADVICE))
