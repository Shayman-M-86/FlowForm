"""Project-owned policy: configured rule overrides and justified suppressions.

Rules encode Claude.md, but the architecture is allowed to evolve. The project
can disable or downgrade a rule in ``[tool.flowcheck]``, and an individual site
can opt out with ``# flowcheck: ignore[RULE] reason``. Both are visible in
review: configuration changes widen ``diff`` to the full application, and every
inline suppression needs a reason and must still match a finding.
"""

import io
import re
import tokenize
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from flowcheck import architecture as a
from flowcheck import registry
from flowcheck.model import Diagnostic

SUPPRESSION = re.compile(r"#\s*flowcheck:\s*ignore\[([^\]]*)\](.*)$")

UNJUSTIFIED = registry.rule(
    "FF-S-001",
    root_cause=None,
    severity="warning",
    confidence="confirmed",
    kind="policy",
    detection="An inline suppression has no reason or names an unknown rule; it is not applied",
    message="Suppression has no justification and is not applied.",
    suggestion="Add the reason after the rule list, e.g. `# flowcheck: ignore[FF-R3-001] reason`.",
)
STALE = registry.rule(
    "FF-S-002",
    root_cause=None,
    severity="warning",
    confidence="confirmed",
    kind="policy",
    detection="An inline suppression no longer matches any finding",
    message="Suppression no longer matches a finding.",
    suggestion="Remove the stale suppression so it cannot hide a future regression.",
)


@dataclass(frozen=True)
class Override:
    """``[[tool.flowcheck.paths]]``: ignore or downgrade rules in some files."""

    match: tuple[str, ...]
    ignore: frozenset[str] = frozenset()
    warn: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Policy:
    ignore: frozenset[str] = frozenset()
    warn: frozenset[str] = frozenset()
    paths: tuple[Override, ...] = ()

    def ignores(self, finding: Diagnostic) -> bool:
        return finding.rule in self.ignore or any(finding.rule in item.ignore for item in self.covering(finding.path))

    def downgrades(self, finding: Diagnostic) -> bool:
        return finding.rule in self.warn or any(finding.rule in item.warn for item in self.covering(finding.path))

    def covering(self, path: str) -> list[Override]:
        return [item for item in self.paths if a.matches(path, item.match)]


@dataclass(frozen=True)
class Suppression:
    path: str
    line: int
    rules: tuple[str, ...]
    reason: str


def known(rule: str) -> bool:
    return rule in registry.suppressible()


def load(root: Path) -> Policy:
    """``[tool.flowcheck]``: project-wide and per-path rule overrides.

    [tool.flowcheck]
    warn = ["FF-R3-004"]              # everywhere
    ignore = ["FF-R9-001"]

    [[tool.flowcheck.paths]]
    match = ["app/integrations/**"]   # repository-relative; "!" excludes
    ignore = ["FF-R8-001"]
    warn = ["FF-R2-003"]
    """
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return Policy()
    settings = tomllib.loads(pyproject.read_text()).get("tool", {}).get("flowcheck")
    if settings is None:
        return Policy()
    if unexpected := settings.keys() - {"ignore", "warn", "paths", "hotspots"}:
        raise ValueError(f"[tool.flowcheck]: unknown keys {sorted(unexpected)}; expected ignore, warn, paths, hotspots")
    overrides = []
    for index, item in enumerate(settings.get("paths", [])):
        where = f"[[tool.flowcheck.paths]] #{index + 1}"
        if not isinstance(item, dict):
            raise ValueError(f"{where} must be a table")
        if unexpected := item.keys() - {"match", "ignore", "warn"}:
            raise ValueError(f"{where}: unknown keys {sorted(unexpected)}; expected match, ignore, warn")
        match = item.get("match")
        if not match or not isinstance(match, list) or not all(isinstance(p, str) for p in match):
            raise ValueError(f"{where}.match must be a non-empty list of path patterns")
        overrides.append(Override(tuple(match), **rule_lists(item, where)))
    return Policy(**rule_lists(settings, "[tool.flowcheck]"), paths=tuple(overrides))


def rule_lists(settings: dict, where: str) -> dict[str, frozenset[str]]:
    values = {}
    for key in ("ignore", "warn"):
        rules = settings.get(key, [])
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
            raise ValueError(f"{where}.{key} must be a list of rule ids")
        if unknown := [rule for rule in rules if not known(rule)]:
            raise ValueError(f"{where}.{key}: unknown rules {unknown}")
        values[key] = frozenset(rules)
    return values


def suppressions(path: str, source: str) -> list[Suppression]:
    found = []
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        match = SUPPRESSION.search(token.string)
        if not match:
            continue
        rules = tuple(r.strip() for r in match[1].split(",") if r.strip())
        reason = match[2].strip().lstrip("-:—").strip()
        line = token.start[0]
        # A comment on its own line covers the statement that follows it.
        if not token.line[: token.start[1]].strip():
            line += 1
        found.append(Suppression(path, line, rules, reason))
    return found


def diagnostic(item: Suppression, rule, message=None, suggestion=None):
    return Diagnostic(
        rule=rule.id,
        root_cause=rule.root_cause,
        path=item.path,
        line=item.line,
        column=1,
        symbol="<suppression>",
        message=message or rule.message,
        evidence=(f"flowcheck: ignore[{', '.join(item.rules)}] {item.reason}".strip(),),
        severity=rule.severity,
        confidence=rule.confidence_for(rule.severity),
        suggestion=suggestion or rule.suggestion,
        anchor=",".join(item.rules),
    )


def could_match(rule: str, active: tuple[str, ...], ran: frozenset[str] | None) -> bool:
    """Whether a suppression of ``rule`` would have met its finding: a
    suppression is only stale when its provider or rule actually ran."""
    if registry.rules()[rule].kind == "provider":
        return rule.startswith(active)
    return ran is None or rule in ran


def apply(
    project,
    findings: list[Diagnostic],
    policy: Policy,
    selected: list[str],
    ran: frozenset[str] | None = None,
) -> tuple[list[Diagnostic], list[Diagnostic]]:
    """Split findings into those reported and those suppressed inline.
    ``ran``: the flowcheck rules analysed, when not all of them were."""
    findings = [replace(f, severity="warning") if policy.downgrades(f) else f for f in findings if not policy.ignores(f)]
    # A provider suppression is only stale when that provider actually ran.
    active = tuple(f"{name}/" for name in selected)
    by_site: dict[tuple[str, int], list[Suppression]] = {}
    remaining, suppressed, notes, used = [], [], [], set()
    for module, source in project.sources.items():
        if "flowcheck:" not in source:
            continue
        for item in suppressions(project.paths[module], source):
            if not item.reason:
                notes.append(diagnostic(item, UNJUSTIFIED))
            elif unknown := [rule for rule in item.rules if not known(rule)]:
                notes.append(
                    diagnostic(
                        item,
                        UNJUSTIFIED,
                        f"Suppression names unknown rules {unknown} and is not applied.",
                        "Use the exact rule id reported by flowcheck.",
                    )
                )
            else:
                by_site.setdefault((item.path, item.line), []).append(item)
    for finding in findings:
        match = next(
            (item for item in by_site.get((finding.path, finding.line), ()) if finding.rule in item.rules),
            None,
        )
        if match is None:
            remaining.append(finding)
        else:
            used.add((match, finding.rule))
            suppressed.append(finding)
    for items in by_site.values():
        for item in items:
            stale = [rule for rule in item.rules if (item, rule) not in used and could_match(rule, active, ran)]
            if stale:
                notes.append(
                    diagnostic(
                        item,
                        STALE,
                        f"Suppression no longer matches a finding: {', '.join(stale)}.",
                    )
                )
    return [*remaining, *notes], suppressed
