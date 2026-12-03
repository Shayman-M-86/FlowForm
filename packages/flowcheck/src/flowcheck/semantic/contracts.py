"""Reviewed security postcondition models, pinned by normalized source hash.

These are reviewed models, not recognition by class name. A changed
implementation loses the modeled guarantees until its contract is reviewed
(``flowcheck contracts``). Astroid normalization excludes comments and
formatting differences.
"""

from hashlib import sha256

from flowcheck import architecture as a

SECURITY_CONTRACTS = {
    a.USER_GUARD_ENTRY: "ddd0c718032b68ceb4e016adf48a1bed08092dcecfdbc2cf171b97e86d5ad51c",
    a.GUARD_ENTRY: "1601e715b3d4dda83a0002878e26e7be2d026196c7e6ab3fc2f6f2829a7dd9df",
    f"{a.AUTH}.__init__": "0675dadfbbaa5de39d5101618f6c83860cdf6358a2b82637c87b7281ba301acd",
    f"{a.AUTH}.authenticate_request": "3153849c5a55219c92d279aff1f735ba9a0606b1c10e10b32fb4b44ec6fdf50f",
    f"{a.AUTH}.user_id": "e6a69166ed1385f102d49c31d77bcea8063ec3aa2fcc4e1f196f1aacf54d1e79",
    a.AUTH0_CLIENT: "55a6f63ee2c4b1a010dd50abe4d14702dfac8f06bee2a2df11563eae8b666bc4",
    f"{a.GUARD}.__init__": "5fdd0b3a96cbd5970edeed466986414a0e274189950817510ea38bf9727afdf1",
    f"{a.GUARD}.__call__": "9f3b99304696e8bd3bf5fa8394bd090b694d82161a98a5a330fb758d69ff4797",
    a.TOKENS_READ: "dde41b86fc8f5b0330a73ca24cc878dcb132bc8b433b27fbff655b2396c82ae4",
    f"{a.GRANT}.applies_to": "e85a3cc6a4e7197bb135f699ff9e6cea49982c8b384151839757919598ad4f24",
    a.GET_GRANT: "4240a63507a7cba4e627398beaddbfc3c7e80dbc94d2796d4ed472c25594c49d",
    a.SERVICE_GUARD_ENTRY: "378c34bf899d8c33b40a3b91984583a0b8a1e671c86a06f7473974890bf5d26a",
    f"{a.SERVICE_GUARD}.__init__": "4aca3bb222c51c4db1242edccc106fa61859c373cc24fa29930bb8e31903c8ee",
    f"{a.SERVICE_GUARD}.__call__": "82c477ccbda2dc24ab1b9c4830cea5a96bb9b611d0b6e863b5b4b0c6f730c1ec",
}

# The reviewed symbols each modeled guarantee depends on.
AUTHENTICATION = (
    f"{a.AUTH}.__init__",
    f"{a.AUTH}.authenticate_request",
    f"{a.AUTH}.user_id",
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
SERVICE_GUARD_DELEGATE = (a.SERVICE_GUARD_ENTRY,)
SERVICE_GUARD = (
    f"{a.SERVICE_GUARD}.__init__",
    f"{a.SERVICE_GUARD}.__call__",
)
USER_GUARD = (a.USER_GUARD_ENTRY,)


# Each reviewed guarantee as one unit a reader relies on without reading it.
# Behaviour complexity (behaviour.py) counts a unit once instead of what runs
# inside it, but only while every symbol in it is reviewed.
UNITS = {
    "authentication": AUTHENTICATION,
    "permission guard": GUARD_DELEGATE + GUARD,
    "service guard": SERVICE_GUARD_DELEGATE + SERVICE_GUARD,
    "user guard": USER_GUARD,
}


def fingerprint(function) -> str:
    return sha256(function.as_string().encode()).hexdigest()


def reviewed(project, symbol: str) -> bool:
    function = project.functions.get(symbol)
    return function is not None and fingerprint(function) == SECURITY_CONTRACTS.get(symbol)


def reviewed_units(project) -> dict[str, str]:
    """Each symbol of a fully reviewed unit, mapped to the unit's name. A unit
    with any changed or missing symbol is left out: its code counts in full."""
    return {symbol: name for name, symbols in UNITS.items() if all(reviewed(project, symbol) for symbol in symbols) for symbol in symbols}


def contract_status(project) -> list[dict]:
    """Compare reviewed security models with the current implementation."""
    rows = []
    for symbol, expected in SECURITY_CONTRACTS.items():
        function = project.functions.get(symbol)
        current = fingerprint(function) if function else None
        rows.append(
            {
                "symbol": symbol,
                "status": "reviewed" if current == expected else "missing" if current is None else "changed",
                "reviewed": expected,
                "current": current,
            }
        )
    return rows
