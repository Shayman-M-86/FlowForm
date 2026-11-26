"""Reviewed security postcondition models, pinned by normalized source hash.

These are reviewed models, not recognition by class name. A changed
implementation loses the modeled guarantees until its contract is reviewed
(``flowcheck contracts``). Astroid normalization excludes comments and
formatting differences.
"""

from hashlib import sha256

from flowcheck import architecture as a

SECURITY_CONTRACTS = {
    a.GUARD_ENTRY: "1601e715b3d4dda83a0002878e26e7be2d026196c7e6ab3fc2f6f2829a7dd9df",
    f"{a.AUTH}.__init__": "08db4f425c5186f6e645b9ab580e5313e7370db48cc0f85b2ea2a1bb7e964299",
    f"{a.AUTH}.authenticate_request": "dbce475b0874439b8d083f9f3a2c4543947cc6563d4b8fdde7ed003efb762324",
    a.AUTH0_CLIENT: "55a6f63ee2c4b1a010dd50abe4d14702dfac8f06bee2a2df11563eae8b666bc4",
    f"{a.GUARD}.__init__": "5fdd0b3a96cbd5970edeed466986414a0e274189950817510ea38bf9727afdf1",
    f"{a.GUARD}.__call__": "8dbf425495aaee375b75071552a07d6b9df78a4b4f8f86dc43f6de8edd260d42",
    a.TOKENS_READ: "d35ee1b0871b84623a08ec750f3e097b605efda514c36cc863ef399ded98d5bf",
    f"{a.GRANT}.applies_to": "0f545ad3633e3140c78752239c52ef0fbfc4db7c16a9609bca7a6e839706a091",
    a.GET_GRANT: "7e97614e384807d28b31a9533474534e849893464fff1d080ba73912285e1b01",
}

# The reviewed symbols each modeled guarantee depends on.
AUTHENTICATION = (
    f"{a.AUTH}.__init__",
    f"{a.AUTH}.authenticate_request",
    a.AUTH0_CLIENT,
)
GUARD_DELEGATE = (a.GUARD_ENTRY,)
GUARD = (
    f"{a.GUARD}.__init__",
    f"{a.GUARD}.__call__",
    a.TOKENS_READ,
    f"{a.GRANT}.applies_to",
    a.GET_GRANT,
)


def fingerprint(function) -> str:
    return sha256(function.as_string().encode()).hexdigest()


def reviewed(project, symbol: str) -> bool:
    function = project.functions.get(symbol)
    return function is not None and fingerprint(function) == SECURITY_CONTRACTS.get(
        symbol
    )


def contract_status(project) -> list[dict]:
    """Compare reviewed security models with the current implementation."""
    rows = []
    for symbol, expected in SECURITY_CONTRACTS.items():
        function = project.functions.get(symbol)
        current = fingerprint(function) if function else None
        rows.append(
            {
                "symbol": symbol,
                "status": "reviewed"
                if current == expected
                else "missing"
                if current is None
                else "changed",
                "reviewed": expected,
                "current": current,
            }
        )
    return rows
