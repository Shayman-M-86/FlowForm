from dataclasses import asdict, dataclass
from hashlib import sha256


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
