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

from flowcheck import registry
from flowcheck.model import Diagnostic

SUPPRESSION = re.compile(r"#\s*flowcheck:\s*ignore\[([^\]]*)\](.*)$")
PROVIDER_PREFIXES = ("ruff/", "pyright/")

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
class Policy:
    ignore: frozenset[str] = frozenset()
    warn: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Suppression:
    path: str
    line: int
    rules: tuple[str, ...]
    reason: str


def known(rule: str) -> bool:
    return rule in registry.suppressible() or rule.startswith(PROVIDER_PREFIXES)


def load(root: Path) -> Policy:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return Policy()
    settings = tomllib.loads(pyproject.read_text()).get("tool", {}).get("flowcheck")
    if settings is None:
        return Policy()
    if unexpected := settings.keys() - {"ignore", "warn"}:
        raise ValueError(
            f"[tool.flowcheck]: unknown keys {sorted(unexpected)}; expected ignore, warn"
        )
    values = {}
    for key in ("ignore", "warn"):
        rules = settings.get(key, [])
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
            raise ValueError(f"[tool.flowcheck].{key} must be a list of rule ids")
        if unknown := [rule for rule in rules if not known(rule)]:
            raise ValueError(f"[tool.flowcheck].{key}: unknown rules {unknown}")
        values[key] = frozenset(rules)
    return Policy(**values)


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


def apply(
    project, findings: list[Diagnostic], policy: Policy, selected: list[str]
) -> tuple[list[Diagnostic], list[Diagnostic]]:
    """Split findings into those reported and those suppressed inline."""
    findings = [
        replace(f, severity="warning") if f.rule in policy.warn else f
        for f in findings
        if f.rule not in policy.ignore
    ]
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
            (
                item
                for item in by_site.get((finding.path, finding.line), ())
                if finding.rule in item.rules
            ),
            None,
        )
        if match is None:
            remaining.append(finding)
        else:
            used.add((match, finding.rule))
            suppressed.append(finding)
    for items in by_site.values():
        for item in items:
            stale = [
                rule
                for rule in item.rules
                if (item, rule) not in used
                and (not rule.startswith(PROVIDER_PREFIXES) or rule.startswith(active))
            ]
            if stale:
                notes.append(
                    diagnostic(
                        item,
                        STALE,
                        f"Suppression no longer matches a finding: {', '.join(stale)}.",
                    )
                )
    return [*remaining, *notes], suppressed
