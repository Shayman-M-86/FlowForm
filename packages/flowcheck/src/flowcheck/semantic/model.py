"""Facts shared by FlowForm execution discovery and semantic rule consumers.

The interpreter records *facts* -- what was constructed, read, validated or
retained, in which execution context. It never decides that something is a
violation; checks subscribe to an ``EventKind`` and apply rule policy.
"""

from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum

from astroid import nodes


@dataclass(frozen=True)
class Source:
    path: str
    line: int
    symbol: str

    def describe(self) -> str:
        return f"{self.path}:{self.line} ({self.symbol})"


@dataclass(frozen=True)
class Value:
    refs: frozenset[str] = frozenset()
    symbol: str = ""
    constant: str | int | bool | None = None
    known: bool = False
    receiver: "Value | None" = None
    captures: tuple[tuple[str, "Value"], ...] = ()


UNKNOWN = Value()


@dataclass(frozen=True)
class Authorization:
    subject: Value
    project: Value
    survey: Value
    permission: str
    fresh: bool
    evidence: tuple[str, ...]


@dataclass
class Object:
    type_name: str
    kind: str
    lifetime: str
    origin: Source
    fields: dict[str, Value] = field(default_factory=dict)
    validated: frozenset[str] = frozenset()
    proof: tuple[str, ...] = ()
    authorization: Authorization | None = None
    closed: bool = False
    owner: str = ""


@dataclass(frozen=True)
class Facts:
    types: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    lifetimes: tuple[str, ...] = ()
    origins: tuple[str, ...] = ()
    validated: tuple[str, ...] = ()
    proof: tuple[str, ...] = ()
    closed: bool = False
    owners: tuple[str, ...] = ()
    identities: tuple[str, ...] = ()
    databases: tuple[str, ...] = ()
    authorization: tuple[str, ...] = ()


@dataclass(frozen=True)
class Context:
    name: str
    lifetime: str
    phase: str


@dataclass
class Frame:
    name: str
    node: nodes.NodeNG
    env: dict[str, Value]
    context: Context
    trace: tuple[str, ...] = ()
    stack: tuple[str, ...] = ()


@dataclass(frozen=True)
class Read:
    result: Value
    source: Source
    trace: tuple[str, ...]


@dataclass
class State:
    heap: dict[str, Object] = field(default_factory=dict)
    reads: dict[tuple, Read] = field(default_factory=dict)
    providers: dict[str, Value] = field(default_factory=dict)

    def copy(self) -> "State":
        return State(
            {
                key: replace(obj, fields=obj.fields.copy())
                for key, obj in self.heap.items()
            },
            self.reads.copy(),
            self.providers.copy(),
        )


@dataclass
class Outcome:
    state: State
    env: dict[str, Value]
    value: Value = UNKNOWN
    stopped: bool = False
    raised: bool = False
    yielded: bool = False


@dataclass(frozen=True)
class Entry:
    symbol: str
    context: str
    lifetime: str
    phase: str
    source: Source
    path: str = ""
    guarantees: tuple[str, ...] = ()


@dataclass(frozen=True)
class Edge:
    source: Source
    target: str
    context: str
    kind: str
    arguments: tuple[tuple[str, Facts], ...]
    trace: tuple[str, ...]
    result: Facts = Facts()
    lifetime: str = "unknown"
    phase: str = "unknown"


class EventKind(StrEnum):
    """Every fact the interpreter records; checks subscribe to these."""

    # A modeled shared dependency (infrastructure client, engine, cache, or an
    # application class core/ constructs) is constructed in some context.
    CONSTRUCTION = "construction"
    # A repository read; ``previous`` is an equivalent read still available.
    READ = "read"
    WRITE = "write"
    # A direct AsyncSession operation.
    DATABASE = "database"
    # Pydantic model_validate on a model type; inputs[0] is the argument.
    VALIDATION = "validation"
    DUMP = "dump"
    # An application-owned object retains an execution-scoped value.
    RETENTION = "retention"
    # A cached dependency provider retains its returned object graph.
    CACHED_REQUEST = "cached_request"
    # A mounted route's declared permission and attached guards.
    ROUTE_SECURITY = "route_security"
    # A core permission lookup; ``detail`` holds the evidence of an already
    # established authorization for the same subject and resource, if any.
    PERMISSION_LOOKUP = "permission_lookup"


@dataclass(frozen=True)
class Event:
    kind: EventKind
    node: nodes.NodeNG
    source: Source
    target: str
    context: str
    inputs: tuple[Facts, ...]
    trace: tuple[str, ...]
    owner: Facts = Facts()
    previous: Read | None = None
    detail: str = ""
    lifetime: str = "unknown"
    phase: str = "unknown"


@dataclass(frozen=True)
class Coverage:
    source: Source
    target: str
    reason: str


@dataclass
class ExecutionGraph:
    entries: list[Entry] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    coverage: list[Coverage] = field(default_factory=list)
    opaque_callbacks: set[str] = field(default_factory=set)

    def summary(self) -> dict:
        issues = sorted(
            {
                (item.source.path, item.source.line, item.target, item.reason)
                for item in self.coverage
            }
        )
        return {
            "complete": not issues,
            "entry_points": len(self.entries),
            "call_edges": len(self.edges),
            "unresolved": [
                {"path": path, "line": line, "target": target, "reason": reason}
                for path, line, target, reason in issues
            ],
        }

    def to_dict(self) -> dict:
        return {
            **self.summary(),
            "opaque_callbacks": sorted(self.opaque_callbacks),
            "entries": [asdict(item) for item in self.entries],
            "edges": [asdict(item) for item in self.edges],
            "operations": [
                {
                    "kind": str(item.kind),
                    "source": asdict(item.source),
                    "target": item.target,
                    "context": item.context,
                    "lifetime": item.lifetime,
                    "phase": item.phase,
                    "inputs": [asdict(fact) for fact in item.inputs],
                    "owner": asdict(item.owner),
                    "trace": item.trace,
                    "detail": item.detail,
                }
                for item in self.events
            ],
        }
