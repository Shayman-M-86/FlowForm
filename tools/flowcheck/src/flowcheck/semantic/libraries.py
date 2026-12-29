"""Call models for third-party libraries: logging, functools, SQLAlchemy,
httpx, Litestar, Advanced Alchemy, Pydantic and the shared key cache.

Each model states what a call returns and which neutral facts it records.
"""

from flowcheck import vocabulary as v
from flowcheck.semantic.calls import CALLS
from flowcheck.semantic.model import UNKNOWN, EventKind


def unit_lifetime(call) -> str:
    # A session opened during startup belongs to that unit of work, not the app.
    return "unit" if call.lifetime == "application" else call.lifetime


# Python standard library -------------------------------------------------------


@CALLS.symbol("logging.getLogger")
def get_logger(call):
    return call.fresh("logging.Logger", "logger", lifetime="application")


@CALLS.method(*v.LOG_METHODS, kinds={"logger"})
def log(call, receiver, facts, method):
    return call.e.constant(None)


@CALLS.symbol("functools.partial")
def partial(call):
    return call.object("partial")


@CALLS.calling("partial")
def call_partial(call, facts):
    fields = call.fields(call.target)
    return call.e.call(
        fields.get("arg0", UNKNOWN),
        call.args,
        {
            **{key: value for key, value in fields.items() if not key.startswith("arg")},
            **call.kwargs,
        },
        call.node,
        call.state,
        call.frame,
    )


@CALLS.symbol("asyncio.run")
def asyncio_run(call):
    return call.args[0] if len(call.args) == 1 else None


@CALLS.method("get", kinds={"dict"})
def dict_get(call, receiver, facts, method):
    key = call.args[1] if len(call.args) > 1 else UNKNOWN
    if not key.known:
        return None
    default = call.args[2] if len(call.args) > 2 else call.e.constant(None)
    return call.fields(receiver).get(str(key.constant), default)


@CALLS.method("append", "extend", kinds={"list"})
def list_add(call, receiver, facts, method):
    if method == "append":
        values = call.args[1:]
    else:
        values = call.e.contents(call.args[1], call.state) if len(call.args) > 1 else []
    fields = call.fields(receiver)
    for value in values:
        fields[str(len(fields))] = value
        call.e.retention(receiver, value, call.node, call.state, call.frame)
    return call.e.constant(None)


# SQLAlchemy ------------------------------------------------------------------------


@CALLS.symbol(*v.PURE_CALLS)
def pure(call):
    return UNKNOWN


@CALLS.symbol(*v.ASYNC_SESSIONS)
def session(call):
    return call.fresh(call.symbol, "session", lifetime=unit_lifetime(call))


@CALLS.symbol(*v.ENGINE_FACTORIES)
def engine_factory(call):
    call.record(EventKind.CONSTRUCTION)
    kind = "session_factory" if call.symbol == v.SESSION_FACTORY else "engine"
    return call.object(kind)


@CALLS.calling("session_factory")
def open_session(call, facts):
    return call.fresh(
        next(iter(sorted(v.ASYNC_SESSIONS))),
        "session",
        lifetime=unit_lifetime(call),
        fields={"database": call.fields(call.target).get("database", UNKNOWN)},
    )


@CALLS.method(*v.POSTGRES_QUERIES, "transaction", kinds={"session"})
def postgres_operation(call, receiver, facts, method):
    if not v.POSTGRES_CONNECTIONS.intersection(facts.types):
        return None
    if method == "transaction":
        return call.fresh(kind="transaction", fields={"session": receiver})
    call.record(EventKind.DATABASE)
    return UNKNOWN


@CALLS.method(*v.SESSION_OPERATIONS, kinds={"session"})
def session_operation(call, receiver, facts, method):
    call.record(EventKind.DATABASE)
    state = call.state
    if method in v.TRANSACTION_BOUNDARIES:
        state.reads.clear()
        for obj in state.heap.values():
            obj.authorization = None
    if method == "close":
        for ref in receiver.refs:
            state.heap[ref].closed = True
    if method == "begin":
        return call.fresh(kind="transaction", fields={"session": receiver})
    return UNKNOWN


# HTTP clients and the worker key cache ---------------------------------------------


@CALLS.symbol(*v.HTTP_CLIENTS, v.SHARED_KEY_CACHE)
def client(call):
    call.record(EventKind.CONSTRUCTION)
    return call.object("client")


# Litestar and Advanced Alchemy ------------------------------------------------------


@CALLS.symbol(v.LITESTAR_PROVIDE)
def provide(call):
    return call.fresh(
        call.symbol,
        "provider",
        lifetime="application",
        fields={
            "target": call.args[0] if call.args else call.kwargs.get("dependency", UNKNOWN),
            "use_cache": call.kwargs.get(
                "use_cache",
                call.args[1] if len(call.args) > 1 else call.e.constant(False),
            ),
        },
    )


@CALLS.symbol(*v.FRAMEWORK_OBJECTS)
def framework_object(call):
    return call.object("framework")


@CALLS.symbol(v.LITESTAR_STATE)
def application_state(call):
    fields = call.e.mapping(call.args[0], call.state) if call.args else {}
    return call.fresh(call.symbol, "state", fields=fields)


@CALLS.prefix(*v.CONFIGURATION_PREFIXES)
def configuration(call):
    return call.object("configuration")


# Pydantic ------------------------------------------------------------------------------


def dumps_model(call, facts):
    return any(call.e.project.is_model(name) for name in facts.types)


@CALLS.method("model_dump", when=dumps_model)
def model_dump(call, receiver, facts, method):
    detail = "options" if call.kwargs or len(call.args) > 1 else ""
    call.record(EventKind.DUMP, [receiver], detail=detail)
    result = call.fresh(kind="dict")
    for ref in result.refs:
        call.state.heap[ref].proof = (*facts.proof, "model_dump")
    return result
