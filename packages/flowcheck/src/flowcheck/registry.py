"""The rule registry: every flowcheck rule declares itself here, once.

A rule is metadata (id, root cause, severity, message, suggestion and its
documentation row) plus one or more checks. A check subscribes to one subject
the engine visits, and yields ``Hit`` objects; it never builds a
``Diagnostic`` itself. Everything else -- the known-rule list used by
configuration and suppressions, metrics, the README tables and the
``flowcheck rules`` command -- is derived from this registry.

Provider rules (``kind="provider"``, ids such as ``pyright/reportUnreachable``)
have no checks: they are the allowlist of Ruff, Pyrefly and Pyright
diagnostics flowcheck consumes, declared in ``providers.py``.

    R3_004 = rule("FF-R3-004", root_cause="R3", severity="error", ...)

    @R3_004.check(CallSite)
    def http_error(call, ctx):
        if ...:
            yield hit(call.node, "evidence")
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from astroid import nodes

# A suggestion is never a failure: `flowcheck suggest` lists it, `check` and
# `diff` leave it out (see analyse_all in cli.py).
Severity = Literal["error", "warning", "suggestion"]
# Categories by rule-id letter: R (root causes), S (suppressions), C
# (complexity), M (modernisation), N (convention).
CATEGORIES = {"R": "root-cause", "S": "suppression", "C": "complexity", "M": "modernisation", "N": "convention"}
Kind = Literal["analysis", "policy", "provider"]
Input = Literal["source", "imports", "symbols", "execution", "contracts", "complexity", "repository"]

# Supplementary counts in check/diff output, keyed by the root causes they sum.
METRICS: dict[str, tuple[str, ...]] = {
    "redundant_operations": ("R6",),
    "architectural_violations": ("R3",),
    "potentially_unnecessary_abstractions": ("R1",),
}


@dataclass(frozen=True)
class Location:
    """An explicit report location when the node's own position is not wanted."""

    path: str
    line: int
    symbol: str


@dataclass(frozen=True)
class Hit:
    """One detection. Unset fields fall back to the rule's declared defaults."""

    node: nodes.NodeNG
    evidence: tuple[str, ...]
    message: str | None = None
    suggestion: str | None = None
    severity: Severity | None = None
    confidence: str | None = None  # high, medium or low, for a suggestion
    location: Any = None  # Location or semantic Source (path, line, symbol)
    symbol: str | None = None
    anchor: str | None = None


def hit(node, *evidence: str, **overrides) -> Hit:
    return Hit(node, tuple(evidence), **overrides)


@dataclass(frozen=True)
class Check:
    rule: Rule
    subject: Any  # a site class from flowcheck.sites, or a semantic EventKind
    function: Callable[..., Iterable[Hit]]
    # A fallback check covers sites the semantic model cannot reach; where a
    # primary check reports the same finding, the primary's report wins.
    fallback: bool = False


@dataclass(eq=False)
class Rule:
    id: str
    root_cause: str | None
    severity: Severity
    message: str
    suggestion: str
    detection: str  # one-line description for documentation
    severity_note: str = ""  # documentation override, e.g. a split severity
    confidence: str = ""  # default: confirmed for errors, suspected for warnings
    supersedes: tuple[str, ...] = ()  # rules dropped at this rule's sites
    # Where the rule applies: repository-relative path patterns (``!`` excludes),
    # matched against the file each subject is in. Empty means all of app/.
    paths: tuple[str, ...] = ()
    kind: Kind = "analysis"
    checks: list[Check] = field(default_factory=list)
    # Opt into narrower invalidation only when every check has that contract.
    inputs: tuple[Input, ...] = ("repository",)
    scope: Literal["file", "repository"] = "repository"

    def __post_init__(self):
        allowed = {"source", "imports", "symbols", "execution", "contracts", "complexity", "repository"}
        if not self.inputs or set(self.inputs) - allowed:
            raise ValueError(f"{self.id}: invalid rule inputs {self.inputs}")
        if self.scope not in {"file", "repository"} or (self.scope == "repository" and "source" in self.inputs):
            raise ValueError(f"{self.id}: source inputs require file scope")

    def check(self, subject, *, fallback: bool = False):
        def register(function):
            self.checks.append(Check(self, subject, function, fallback))
            return function

        return register

    @property
    def category(self) -> str:
        letter = self.id.split("-")[1][:1] if self.id.startswith("FF-") else ""
        return CATEGORIES.get(letter, "provider")

    def confidence_for(self, severity: str) -> str:
        return self.confidence or ("confirmed" if severity == "error" else "suspected")

    def to_dict(self) -> dict:
        return {
            "rule": self.id,
            "root_cause": self.root_cause,
            "severity": self.severity,
            "kind": self.kind,
            "detection": self.detection,
            "message": self.message,
            "suggestion": self.suggestion,
            "supersedes": list(self.supersedes),
            "paths": list(self.paths),
            "inputs": list(self.inputs),
            "scope": self.scope,
        }

    def applies_to(self) -> str:
        if not self.paths:
            return "all of `app/`"
        return ", ".join(f"not `{p[1:]}`" if p.startswith("!") else f"`{p}`" for p in self.paths)

    def table_row(self) -> str:
        severity = self.severity_note or self.severity.capitalize()
        return f"| `{self.id}` | {self.root_cause or '—'} | {self.detection} | {self.applies_to()} | {severity} |"


_RULES: dict[str, Rule] = {}


def rule(id: str, **spec) -> Rule:
    if id in _RULES:
        raise ValueError(f"Rule {id} is declared twice")
    declared = Rule(id=id, **spec)
    _RULES[id] = declared
    return declared


def rules() -> dict[str, Rule]:
    """Every declared rule, ordered by id. Importing the ``flowcheck`` package
    registers them all (see ``flowcheck/__init__.py``)."""
    return dict(sorted(_RULES.items()))


def suppressible() -> frozenset[str]:
    """Rule ids that configuration and inline suppressions may name."""
    return frozenset(id for id, item in rules().items() if item.kind != "policy")


def provider_rules(provider: str) -> dict[str, Rule]:
    """The allowlisted diagnostics of one provider, by the provider's own code."""
    prefix = f"{provider}/"
    return {id.removeprefix(prefix): item for id, item in rules().items() if item.kind == "provider" and id.startswith(prefix)}


def checks() -> list[Check]:
    return [check for item in rules().values() for check in item.checks]


def documentation_table(provider: bool = False) -> list[str]:
    """flowcheck's own rules, or (``provider=True``) the provider allowlist."""
    return [item.table_row() for item in rules().values() if (item.kind == "provider") == provider]
