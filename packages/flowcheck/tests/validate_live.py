"""Explicit live validation: temporary violations, restored even on failure.

Run from the repository with the flowcheck and dev dependency groups installed.
This is intentionally separate from the ordinary pytest suite.
"""

import json
from textwrap import dedent

from flowcheck import git
from flowcheck.cli import report
from rule_cases import CASES
from test_flowcheck import REPO_SOURCE, REPOSITORY, write_variant

# Cases expressed as appended source; validate_semantics_live.py covers the
# scenario-builder cases that edit several files.
APPENDED = [case for case in CASES if isinstance(case.bad, str)]


def main():
    root = REPOSITORY
    touched = {case.target for case in APPENDED} | {
        "app/core/container.py",
        "app/features/surveys/repository.py",
    }
    originals = {
        path: (root / path).read_bytes() if (root / path).exists() else None
        for path in touched
    }
    original_status = git.git(root, "status", "--porcelain=v1", "-z")
    results = []
    try:
        (root / "app/features/surveys/repository.py").write_text(dedent(REPO_SOURCE))
        container = root / "app/core/container.py"
        container.write_text(
            container.read_text()
            + "\nfrom app.features.surveys.service import ProbeService\n\ndef build_probe():\n    return ProbeService()\n"
        )
        for case in APPENDED:
            rule, target, selected = case.rule, case.target, list(case.providers)
            path = root / target
            original = path.read_bytes() if path.exists() else None
            prefix = original.decode() if original is not None else ""
            for label, source in (
                ("incorrect", case.bad),
                *zip(("corrected", "necessary"), case.clean),
            ):
                write_variant(root, target, prefix, source)
                result, _ = report(root, "diff", "HEAD", selected)
                found = [
                    finding
                    for finding in result["diagnostics"]["introduced"]
                    if finding["rule"] == rule and finding["path"] == target
                ]
                assert bool(found) == (label == "incorrect"), (rule, label, result)
                if found:
                    assert found[0]["line"] > len(prefix.splitlines())
                    assert found[0]["evidence"] and found[0]["root_cause"]
                results.append({"rule": rule, "configuration": label, "passed": True})
            if original is None:
                path.unlink()
            else:
                path.write_bytes(original)
    finally:
        for relative, original in originals.items():
            path = root / relative
            if original is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(original)
    assert original_status == git.git(root, "status", "--porcelain=v1", "-z")
    assert all(
        ((root / path).read_bytes() if (root / path).exists() else None) == original
        for path, original in originals.items()
    )
    print(json.dumps({"checks": results, "restored": True}, indent=2))


if __name__ == "__main__":
    main()
