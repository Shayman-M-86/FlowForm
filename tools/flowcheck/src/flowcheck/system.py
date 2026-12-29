"""The system model: endpoints, data, stores and the contracts between them.

Function-level analysis sees handlers one at a time. The system model sees the
application as data moving between components: which endpoint consumes and
produces which identities, which store and table each operation reads or
writes, which fields reach the client, and which guarantees must hold before
an operation runs. It is built from two sources:

extracted from the code (nothing to maintain)
    endpoints     every mounted route: method, path, handler, the entry points
                  that run before it (middleware, guards), its parameters with
                  their identities, its response schema
    tables        every ORM model: table name, store (by its declarative base),
                  columns with their identities
    effects       the database reads and writes an endpoint's handler performs,
                  attributed to tables through the ORM models the reading or
                  writing function names (operations.py)
    exposure      the response schema's fields, nested schemas included

declared in ``system.toml`` (what the code cannot say)
    stores        which declarative base is which store
    identities    what each id type identifies, which stores may hold it, and
                  whether it is personal or secret
    sensitive     field names that must never reach a client
    guarantees    named properties (authenticated, authorized, ...), the
                  functions that establish them and how long they last
    operations    per endpoint: the guarantees it requires, what it establishes,
                  its effects and the identities it produces

The rules in checks/system_rules.py hold the code to the declarations.
Identities are resolved through annotations and type aliases, so ``SurveyId``,
``PathSurveyId`` and ``Mapped[SurveyId | None]`` are all the survey identity.
"""

import re
import tomllib
from dataclasses import dataclass, field
from functools import cached_property
from importlib.resources import files

import networkx as nx
from astroid import nodes

from flowcheck import behaviour
from flowcheck.operations import query_tables, statement_parts, writes_with

DECLARATIONS_FILE = "system.toml"
LIFETIMES = ("request", "transaction", "persistent", "time-limited")


@dataclass(frozen=True)
class Identity:
    name: str
    entity: str
    stores: tuple[str, ...]  # stores allowed to hold it; empty: any
    classification: str = "identifier"  # identifier, personal or secret


@dataclass(frozen=True)
class Guarantee:
    name: str
    established_by: tuple[str, ...]
    lifetime: str


@dataclass(frozen=True)
class Contract:
    operation: str  # "METHOD /path"
    requires: tuple[str, ...]
    establishes: tuple[str, ...]
    effects: tuple[str, ...]  # "read:<table>", "write:<table>", "read:database"
    produces: tuple[str, ...]


@dataclass(frozen=True)
class Declarations:
    stores: dict[str, str]
    identities: dict[str, Identity]
    sensitive: tuple[str, ...]
    guarantees: dict[str, Guarantee]
    contracts: dict[str, Contract]


@dataclass(frozen=True)
class Field:
    name: str
    identity: str  # "" when the annotation names none
    line: int


@dataclass
class Table:
    name: str
    model: str  # qualified ORM class
    store: str
    columns: list[Field] = field(default_factory=list)


@dataclass
class Endpoint:
    key: str  # "GET /projects/{project_id}/surveys/{survey_id}"
    handler: str
    entries: tuple[str, ...]  # everything that runs before the handler
    parameters: list[Field] = field(default_factory=list)
    response: str = ""  # qualified response schema, when one is declared


def load(text: str | None = None) -> Declarations:
    raw = tomllib.loads(text if text is not None else files("flowcheck").joinpath(DECLARATIONS_FILE).read_text())
    identities = {
        name: Identity(name, spec.get("entity", ""), tuple(spec.get("stores", ())), spec.get("classification", "identifier"))
        for name, spec in raw.get("identities", {}).items()
    }
    guarantees = {}
    for name, spec in raw.get("guarantees", {}).items():
        lifetime = spec.get("lifetime", "request")
        if lifetime not in LIFETIMES:
            raise ValueError(f"{DECLARATIONS_FILE}: guarantee {name!r} has lifetime {lifetime!r}; expected one of {', '.join(LIFETIMES)}")
        guarantees[name] = Guarantee(name, tuple(spec.get("established_by", ())), lifetime)
    contracts = {}
    for key, spec in raw.get("operations", {}).items():
        for needed in [*spec.get("requires", ()), *spec.get("establishes", ())]:
            if needed not in guarantees:
                raise ValueError(f"{DECLARATIONS_FILE}: operation {key!r} names unknown guarantee {needed!r}")
        for produced in spec.get("produces", ()):
            if produced not in identities:
                raise ValueError(f"{DECLARATIONS_FILE}: operation {key!r} produces unknown identity {produced!r}")
        contracts[key] = Contract(
            key,
            tuple(spec.get("requires", ())),
            tuple(spec.get("establishes", ())),
            tuple(spec.get("effects", ())),
            tuple(spec.get("produces", ())),
        )
    return Declarations(raw.get("stores", {}), identities, tuple(raw.get("sensitive", {}).get("fields", ())), guarantees, contracts)


def route_key(method: str, path: str) -> str:
    return f"{method.upper()} {re.sub(r'\{(\w+):[^}]+\}', r'{\1}', path)}"


class System:
    def __init__(self, project, declarations: Declarations | None = None):
        self.project = project
        self.declared = declarations or load()

    # Identities -------------------------------------------------------------------

    def identity_of(self, annotation, depth: int = 0) -> str:
        """The declared identity an annotation names, through type aliases."""
        if annotation is None or depth > 4:
            return ""
        for node in [annotation, *annotation.nodes_of_class((nodes.Name, nodes.Attribute))]:
            if not isinstance(node, (nodes.Name, nodes.Attribute)):
                continue
            resolved = self.project.resolve(node)
            short = (resolved or node.as_string()).rsplit(".", 1)[-1]
            if short in self.declared.identities:
                return short
            value = self.alias_value(resolved)
            if value is not None:
                found = self.identity_of(value, depth + 1)
                if found:
                    return found
        return ""

    def alias_value(self, qualified: str):
        """The right-hand side of a module-level alias (``X = Annotated[...]``,
        ``type X = ...``), or None."""
        module, _, name = qualified.rpartition(".")
        tree = self.project.modules.get(module)
        if tree is None:
            return None
        for node in tree.body:
            if isinstance(node, nodes.TypeAlias) and node.name.name == name:
                return node.value
            if isinstance(node, nodes.Assign) and any(isinstance(t, nodes.AssignName) and t.name == name for t in node.targets):
                return node.value
        return None

    # Stores and tables ------------------------------------------------------------

    @cached_property
    def tables(self) -> dict[str, Table]:
        """ORM models by qualified class name."""
        found = {}
        for name, cls in self.project.classes.items():
            store = next((self.declared.stores[base] for base in self.project.ancestors(name) if base in self.declared.stores), "")
            table = next(
                (
                    item.value.value
                    for item in cls.body
                    if isinstance(item, nodes.Assign)
                    and any(getattr(t, "name", "") == "__tablename__" for t in item.targets)
                    and isinstance(item.value, nodes.Const)
                ),
                "",
            )
            if not store or not table:
                continue
            columns = [
                Field(item.target.name, self.identity_of(item.annotation), item.lineno or 0)
                for item in cls.body
                if isinstance(item, nodes.AnnAssign) and isinstance(item.target, nodes.AssignName) and "Mapped" in item.annotation.as_string()
            ]
            found[name] = Table(table, name, store, columns)
        found |= self.core_tables()
        return found

    def core_tables(self) -> dict[str, Table]:
        """Module-level ``Table("name", Base.metadata, ...)`` objects (association
        tables), by qualified variable name; their columns name no identity."""
        found = {}
        for module, tree in self.project.modules.items():
            for node in tree.body:
                if not (isinstance(node, nodes.Assign) and isinstance(node.value, nodes.Call) and len(node.targets) == 1):
                    continue
                target, call = node.targets[0], node.value
                if not isinstance(target, nodes.AssignName) or self.project.resolve(call.func) not in {"sqlalchemy.Table", "sqlalchemy.schema.Table"}:
                    continue
                if len(call.args) < 2 or not isinstance(call.args[0], nodes.Const) or not isinstance(call.args[1], nodes.Attribute):
                    continue
                store = self.declared.stores.get(self.project.resolve(call.args[1].expr), "")
                if store:
                    qualified = f"{module}.{target.name}"
                    found[qualified] = Table(call.args[0].value, qualified, store)
        return found

    @cached_property
    def tables_by_name(self) -> dict[str, Table]:
        return {table.name: table for table in self.tables.values()}

    def tables_named_in(self, function) -> list[Table]:
        named = []
        for node in function.nodes_of_class((nodes.Name, nodes.Attribute)):
            table = self.tables.get(self.project.resolve(node))
            if table is not None and table not in named:
                named.append(table)
        return named

    # Endpoints --------------------------------------------------------------------

    @cached_property
    def graphs(self):
        return self.project.facts.graph

    @cached_property
    def endpoints(self) -> dict[str, Endpoint]:
        found = {}
        for entry in self.graphs.execution.entries:
            if not entry.context.startswith("request:") or entry.phase != "handler" or entry.symbol not in self.project.functions:
                continue
            _, method, rest = entry.context.split(":", 2)
            key = route_key(method, rest.rsplit(":", 1)[0])
            before = tuple(
                other.symbol
                for other in self.graphs.execution.entries
                if other.context == entry.context and other.symbol != entry.symbol and other.symbol in self.project.functions
            )
            handler = self.project.functions[entry.symbol]
            parameters = [
                Field(arg.name, self.identity_of(annotation), arg.lineno or 0)
                for arg, annotation in zip(handler.args.args or [], handler.args.annotations or [], strict=False)
                if arg.name not in {"self", "cls"}
            ]
            response = self.project.resolve(handler.returns) if handler.returns is not None else ""
            found[key] = Endpoint(key, entry.symbol, before, parameters, response if response in self.project.classes else "")
        return found

    @cached_property
    def runs(self) -> nx.DiGraph:
        return behaviour.runs(self.graphs)

    def reached(self, function: str) -> set[str]:
        return {function, *nx.descendants(self.runs, function)} if function in self.runs else {function}

    def effects(self, endpoint: Endpoint) -> dict[str, list]:
        """``"read:<table>"`` / ``"write:<table>"`` (or ``:database`` when no
        model is named) -> the operations performing it, for the handler and
        everything it runs.

        Each operation is attributed by its own statement: the table inside an
        ``insert``/``update``/``delete`` (or passed to ``session.add``) is
        written, every other table the statement names is read. A call into
        another app function is not attributed: that function's own operations
        are counted where they happen."""
        model = self.project.facts.operations
        found: dict[str, list] = {}
        for name in sorted(self.reached(endpoint.handler)):
            function = self.project.functions.get(name)
            for item in model.of(name):
                if item.resource != "database" or item.kind not in {"read", "write"} or item.target in self.project.functions:
                    continue
                reads, writes = self.statement_tables(item)
                if not reads and not writes and function is not None:
                    # The statement names no model (a variable holding one, a
                    # raw SQL ping): fall back to what the function names.
                    named = self.tables_named_in(function)
                    reads, writes = (named, []) if item.kind == "read" else ([], named)
                for kind, tables in (("read", reads), ("write", writes)):
                    for table in tables:
                        found.setdefault(f"{kind}:{table.name}", []).append(item)
                if not reads and not writes:
                    found.setdefault(f"{item.kind}:database", []).append(item)
        return found

    def named(self, node) -> list[Table]:
        """Tables an expression names directly or through relationships.

        Statement parts and builder return values are followed centrally by
        statement_parts; unrelated builder statements do not name SQL tables.
        """
        tables = []

        def add(table):
            if table is not None and table not in tables:
                tables.append(table)

        for item in [node, *node.nodes_of_class((nodes.Name, nodes.Attribute))]:
            if isinstance(item, nodes.Name):
                resolved = self.project.resolve(item)
                add(self.tables.get(resolved))
            elif isinstance(item, nodes.Attribute) and isinstance(item.expr, nodes.Name):
                for table in self.relationship_tables(self.project.resolve(item.expr), item.attrname):
                    add(table)
        return tables

    @cached_property
    def relationships(self) -> dict[tuple[str, str], list[Table]]:
        """(model, attribute) -> the tables a ``relationship()`` reaches: its
        target model's table and its ``secondary`` association table."""
        by_class_name = {qualified.rsplit(".", 1)[-1]: table for qualified, table in self.tables.items()}
        found: dict[tuple[str, str], list[Table]] = {}
        for qualified in self.tables:
            cls = self.project.classes.get(qualified)
            if cls is None:
                continue
            for item in cls.body:
                if not (isinstance(item, nodes.AnnAssign) and isinstance(item.target, nodes.AssignName) and isinstance(item.value, nodes.Call)):
                    continue
                if self.project.resolve(item.value.func).rsplit(".", 1)[-1] != "relationship":
                    continue
                reached: list[Table | None] = []
                target = item.value.args[0] if item.value.args else None
                if isinstance(target, nodes.Const) and isinstance(target.value, str):
                    reached.append(by_class_name.get(target.value.rsplit(".", 1)[-1]))
                elif target is not None:
                    reached.append(self.tables.get(self.project.resolve(target)))
                for keyword in item.value.keywords or []:
                    if keyword.arg == "secondary":
                        value = keyword.value
                        if isinstance(value, nodes.Const) and isinstance(value.value, str):
                            reached.append(next((t for t in self.tables.values() if t.name == value.value), None))
                        else:
                            # A module-level Table in the model's own module: resolve()
                            # follows imports, not plain assignments.
                            local = f"{value.root().name}.{value.name}" if isinstance(value, nodes.Name) else ""
                            reached.append(self.tables.get(self.project.resolve(value)) or self.tables.get(local))
                found[(qualified, item.target.name)] = [table for table in reached if table is not None]
        return found

    def relationship_tables(self, model: str, attribute: str) -> list[Table]:
        return self.relationships.get((model, attribute), [])

    def statement_tables(self, operation) -> tuple[list[Table], list[Table]]:
        """(tables read, tables written) by one database operation's statement."""
        call = operation.node
        if not isinstance(call, nodes.Call):
            return [], []
        reads, writes = query_tables(self.project, call)
        if reads or writes:
            # Native repositories can refer to a table without importing an ORM model.
            def tables(names):
                return [self.tables_by_name.get(name, Table(name, "", "")) for name in sorted(names)]

            return tables(reads), tables(writes)
        # A statement can be assembled from parts (names holding CTEs or shared
        # column lists, app functions that build it): its tables come from all of them.
        parts = [part for argument in call.args for part in statement_parts(self.project, argument)]
        everything: list[Table] = []
        for part in parts:
            everything += [table for table in self.named(part) if table not in everything]
        if operation.kind != "write":
            return everything, []
        written: list[Table] = []
        for part in parts:
            for write in writes_with(self.project, part):
                if write.args:
                    written += [table for table in self.named(write.args[0]) if table not in written]
        if not written:
            written = everything  # session.add(Model(...)), session.delete(row)
        return [table for table in everything if table not in written], written

    def exposure(self, endpoint: Endpoint) -> list[tuple[str, Field, str]]:
        """(path, field, schema) for every field the response sends, nested
        schemas included; ``schema`` is the class declaring the field."""
        found: list[tuple[str, Field, str]] = []

        def visit(qualified: str, prefix: str, depth: int):
            cls = self.project.classes.get(qualified)
            if cls is None or depth > 3:
                return
            for item in cls.body:
                if not (isinstance(item, nodes.AnnAssign) and isinstance(item.target, nodes.AssignName)):
                    continue
                name = f"{prefix}{item.target.name}"
                found.append((name, Field(item.target.name, self.identity_of(item.annotation), item.lineno or 0), qualified))
                for node in item.annotation.nodes_of_class((nodes.Name, nodes.Attribute)):
                    nested = self.project.resolve(node)
                    if nested in self.project.classes and nested != qualified:
                        visit(nested, f"{name}.", depth + 1)

        if endpoint.response:
            visit(endpoint.response, "", 0)
        return found

    # Guarantees -------------------------------------------------------------------

    def established(self, endpoint: Endpoint) -> dict[str, str]:
        """Guarantee -> how it is established before the handler's work: by an
        entry point that runs first, or by a call in the handler that every
        path out of it passes."""
        found = {}
        for name, guarantee in self.declared.guarantees.items():
            establishers = set(guarantee.established_by)
            entry = next((item for item in endpoint.entries if item in establishers or self.reached(item) & establishers), None)
            if entry is not None:
                found[name] = f"{entry} runs before the handler"
                continue
            handler = self.project.functions[endpoint.handler]
            graph = self.project.facts.cfg(handler)
            for call in handler.nodes_of_class(nodes.Call):
                target = self.project.resolve(call.func)
                if target in establishers or (target in self.project.functions and self.reached(target) & establishers):
                    statement = call.statement()
                    first = next(iter(graph.graph.successors("ENTRY")), None)
                    if statement in graph.graph and (first is statement or graph.escape(first, [statement]) is None):
                        found[name] = f"{endpoint.handler} calls {target} on every path (line {call.lineno})"
                        break
        return found

    def establishable(self, guarantee: str) -> list[str]:
        """Where a guarantee can come from: operations declaring it, or an
        existing establishing function."""
        sources = [contract.operation for contract in self.declared.contracts.values() if guarantee in contract.establishes]
        sources += [name for name in self.declared.guarantees[guarantee].established_by if name in self.project.functions]
        return sources

    # Query support ----------------------------------------------------------------

    def uses_of(self, identity: str) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {"consumed by": [], "produced by": [], "stored in": [], "exposed by": []}
        for endpoint in self.endpoints.values():
            if any(item.identity == identity for item in endpoint.parameters):
                found["consumed by"].append(endpoint.key)
            if any(item.identity == identity for _, item, _ in self.exposure(endpoint)):
                found["exposed by"].append(endpoint.key)
            contract = self.declared.contracts.get(endpoint.key)
            if contract and identity in contract.produces:
                found["produced by"].append(endpoint.key)
        for table in self.tables.values():
            for column in table.columns:
                if column.identity == identity:
                    found["stored in"].append(f"{table.store}.{table.name}.{column.name}")
        return found
