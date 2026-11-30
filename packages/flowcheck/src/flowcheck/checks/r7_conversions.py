"""R7: unnecessary data-shape conversions, and expressions with a simpler
equivalent form (equality saturation, egraph.py)."""

from astroid import nodes

from flowcheck import egraph
from flowcheck.registry import hit, rule
from flowcheck.sites import CallSite, FunctionSite
from flowcheck.syntax import body_call, call_arguments

MODEL_ROUND_TRIP = rule(
    "FF-R7-001",
    root_cause="R7",
    severity="warning",
    detection="A locally constructed Pydantic model is dumped to a dictionary and fed into another model",
    message="Potentially unnecessary model-to-dictionary-to-model round trip.",
    suggestion="Construct the required result directly if the intermediate schema adds no validation or transformation.",
)

SIMPLER_FORM = rule(
    "FF-R7-002",
    root_cause="R7",
    severity="warning",
    detection=f"Equality saturation over a function's side-effect-free expressions finds an equivalent form at least {egraph.SIMPLER} operations cheaper than the one written (tuple built to be indexed, double negation, identical branches, literal decisions, pure one-line helpers)",
    message="This expression builds or computes more than its value needs: an equivalent, simpler form exists.",
    suggestion="Write the simpler form.",
)


def saturated(ctx, function) -> egraph.Function:
    return ctx.memo(("egraph", function.qname()), lambda: egraph.analyse(ctx.project, function, ctx.effects.is_pure))


@SIMPLER_FORM.check(FunctionSite)
def simpler_form(site, ctx):
    for expression, written, cheapest, form in saturated(ctx, site.node).simpler():
        yield hit(
            expression,
            f"`{expression.as_string()}` costs {written} operations as written",
            f"An equivalent form costs {cheapest}: `{form}`",
        )


def is_model_validate(project, call) -> bool:
    return isinstance(call.func, nodes.Attribute) and call.func.attrname == "model_validate" and project.is_model(project.resolve(call.func.expr))


def dumped_receiver(value):
    """The receiver of a plain ``x.model_dump()`` call, else None."""
    if (
        isinstance(value, nodes.Call)
        and isinstance(value.func, nodes.Attribute)
        and value.func.attrname == "model_dump"
        and not value.args
        and not value.keywords
    ):
        return value.func.expr
    return None


def local_model(project, receiver) -> str:
    """The model type a local name was assigned from, if it is unambiguous."""
    if not isinstance(receiver, nodes.Name):
        return ""
    _, definitions = receiver.lookup(receiver.name)
    if len(definitions) != 1 or not isinstance(definitions[0], nodes.AssignName):
        return ""
    constructed = body_call(definitions[0].parent)
    if not constructed:
        return ""
    if isinstance(constructed.func, nodes.Attribute) and constructed.func.attrname == "model_validate":
        return project.resolve(constructed.func.expr)
    return project.resolve(constructed.func)


@MODEL_ROUND_TRIP.check(CallSite)
def model_round_trip(call, ctx):
    # Round trips between two Pydantic models need investigation; direct
    # conversion from a different representation is legitimate.
    project = ctx.project
    if not (project.is_model(call.target) or is_model_validate(project, call.node)):
        return
    for value in call_arguments(call.node):
        receiver = dumped_receiver(value)
        if receiver is None:
            continue
        model = local_model(project, receiver)
        if project.is_model(model) and not project.has_custom_validation(model):
            yield hit(call.node, f"Intermediate model: {model}", call.node.as_string())
