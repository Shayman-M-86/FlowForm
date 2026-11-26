from dataclasses import asdict, dataclass
from hashlib import sha256

# Every flowcheck-owned rule id; provider rules keep their own namespaces.
RULES = frozenset(
    {
        "FF-R1-001",
        "FF-R2-001",
        "FF-R2-002",
        "FF-R2-003",
        "FF-R2-004",
        "FF-R2-005",
        "FF-R3-001",
        "FF-R3-002",
        "FF-R3-003",
        "FF-R3-004",
        "FF-R3-005",
        "FF-R4-001",
        "FF-R5-001",
        "FF-R5-002",
        "FF-R5-004",
        "FF-R5-005",
        "FF-R6-001",
        "FF-R7-001",
        "FF-R9-001",
    }
)


@dataclass(frozen=True)
class Diagnostic:
    rule: str
    root_cause: str | None
    path: str
    line: int
    column: int
    symbol: str
    message: str
    evidence: tuple[str, ...]
    severity: str
    confidence: str
    suggestion: str
    anchor: str
    provider: str = "flowcheck"

    def identity(self, path: str | None = None) -> tuple[str, ...]:
        return (path or self.path, self.symbol, self.rule, self.anchor, self.severity)

    def to_dict(self) -> dict:
        result = asdict(self)
        result["fingerprint"] = sha256("\0".join(self.identity()).encode()).hexdigest()[
            :20
        ]
        del result["anchor"]
        return result


def ordered(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    return sorted(diagnostics, key=lambda d: (d.path, d.line, d.column, d.rule))
