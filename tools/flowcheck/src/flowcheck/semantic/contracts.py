"""Reviewed code, pinned by normalized source hash: security postcondition
models, and failure translations.

These are reviewed models, not recognition by class name. A changed
implementation loses the modeled guarantees until its contract is reviewed
(``flowcheck contracts``). Astroid normalization excludes comments and
formatting differences.

A failure translation raises a provider's failures as application errors.
Its callers rely on that the way they rely on a library call, so behaviour
complexity counts it as one unit, like a security contract. It carries no
security guarantee: the security rules never read these pins.
"""

from hashlib import sha256

from flowcheck import architecture as a

SECURITY_CONTRACTS = {
    a.USER_GUARD_ENTRY: "ddd0c718032b68ceb4e016adf48a1bed08092dcecfdbc2cf171b97e86d5ad51c",
    a.GUARD_ENTRY: "1601e715b3d4dda83a0002878e26e7be2d026196c7e6ab3fc2f6f2829a7dd9df",
    f"{a.AUTH}.__init__": "34a155315fe789a07f86ba8b8c0b8f51600612265ce4781c04807d24b0d1bfa3",
    f"{a.AUTH}.authenticate_request": "077922b8ae258859c5dcff9667b71ffcd5fba25e60dc8edbfb00ae5a54a60296",
    f"{a.AUTH}.user_id": "e6a69166ed1385f102d49c31d77bcea8063ec3aa2fcc4e1f196f1aacf54d1e79",
    a.AUTH0_CLIENT: "9f2cc649d24459ce9f5472e52f9f53702939467b7841d4820c12cf4023717902",
    f"{a.GUARD}.__init__": "9e8f4597804afd78e7c5b334b7153438a60cfbd8b177d42fb897ac9ba0a27439",
    f"{a.GUARD}.__call__": "55f923cfa13c7be16ea0b38ff8cc8904c90baf9282542a0dd0313ae3be5075ed",
    a.JWT_VERIFIER_METHOD: "a44e32dc69be3b3ce4d3383203d89147026ee8798c9df2f63691fa953477ad87",
    a.TOKENS_READ: "3d9027c3bc8782786303f0393873a0113cd5dbce82a228e6c0f09c783954df45",
    f"{a.GRANT}.applies_to": "e85a3cc6a4e7197bb135f699ff9e6cea49982c8b384151839757919598ad4f24",
    a.GET_GRANT: "93e336c0dc4adfab5611a906f3c87321f697ead7652f6a593a99806c6b7f7a43",
    a.MACHINE_GUARD_ENTRY: "060539b6a8642df44de4606858f852d9fd34f76eff8b88d91054d17e1b32173b",
    f"{a.MACHINE_GUARD}.__init__": "4aca3bb222c51c4db1242edccc106fa61859c373cc24fa29930bb8e31903c8ee",
    f"{a.MACHINE_GUARD}.__call__": "6cff7b0eba075f7f69f58ab2b116e8f1715ddb3646d7e064eb686370cd8a8ee3",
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
    a.JWT_VERIFIER_METHOD,
    f"{a.GRANT}.applies_to",
    a.GET_GRANT,
)
MACHINE_GUARD_DELEGATE = (a.MACHINE_GUARD_ENTRY,)
MACHINE_GUARD = (
    f"{a.MACHINE_GUARD}.__init__",
    f"{a.MACHINE_GUARD}.__call__",
)
USER_GUARD = (a.USER_GUARD_ENTRY,)


# Reviewed failure translations, pinned like the security contracts but kept
# apart from them.
TRANSLATION_CONTRACTS = {
    a.AUTH0_MANAGEMENT_ERRORS: "c8fb9c5d295b3719f4e9c0815a0b382c2de7a9aef6f465cba3a09cb31a0e6282",
    a.AUTH0_API_ERROR: "95dd8ce44d57c1d6be674666bf146c3c60c8219b1545da4423acb81c2fb24140",
}
TRANSLATION_UNITS = {
    "auth0 failure translation": (a.AUTH0_MANAGEMENT_ERRORS, a.AUTH0_API_ERROR),
}


# Each reviewed guarantee as one unit a reader relies on without reading it.
# Behaviour complexity (behaviour.py) counts a unit once instead of what runs
# inside it, but only while every symbol in it is reviewed.
UNITS = {
    "authentication": AUTHENTICATION,
    "permission guard": GUARD_DELEGATE + GUARD,
    "machine client guard": MACHINE_GUARD_DELEGATE + MACHINE_GUARD,
    "user guard": USER_GUARD,
}


def fingerprint(function) -> str:
    return sha256(function.as_string().encode()).hexdigest()


def matches(project, symbol: str, pins: dict[str, str]) -> bool:
    function = project.functions.get(symbol)
    return function is not None and fingerprint(function) == pins.get(symbol)


def reviewed(project, symbol: str) -> bool:
    """Whether a security contract's implementation is the reviewed one."""
    return matches(project, symbol, SECURITY_CONTRACTS)


def all_units() -> dict[str, tuple[str, ...]]:
    """Every unit behaviour complexity may count once: security and translation."""
    return {**UNITS, **TRANSLATION_UNITS}


def all_pins() -> dict[str, dict[str, str]]:
    """Every pinned hash, by kind; part of the persistent model's cache key."""
    return {"security": SECURITY_CONTRACTS, "translation": TRANSLATION_CONTRACTS}


def reviewed_units(project) -> dict[str, str]:
    """Each symbol of a fully reviewed unit, mapped to the unit's name. A unit
    with any changed or missing symbol is left out: its code counts in full."""
    pins = {**SECURITY_CONTRACTS, **TRANSLATION_CONTRACTS}
    return {symbol: name for name, symbols in all_units().items() if all(matches(project, symbol, pins) for symbol in symbols) for symbol in symbols}


def contract_status(project) -> list[dict]:
    """Compare every pinned implementation with the current one."""
    rows = []
    for kind, pins in all_pins().items():
        for symbol, expected in pins.items():
            function = project.functions.get(symbol)
            current = fingerprint(function) if function else None
            rows.append(
                {
                    "symbol": symbol,
                    "kind": kind,
                    "status": "reviewed" if current == expected else "missing" if current is None else "changed",
                    "reviewed": expected,
                    "current": current,
                }
            )
    return rows
