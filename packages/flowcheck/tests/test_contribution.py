"""Abstraction contribution: what each function adds, and who calls it."""

from textwrap import dedent

import pytest

pytest.importorskip("flowcheck")

from flowcheck.contribution import classify  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from support import SERVICE, append, build_module  # noqa: E402

PROBES = """
class Box:
    def __init__(self, size, label="box"):
        self.size = size

def forwards(a, b):
    return combine(a, b)

def combine(a, b):
    return a + b

def constant():
    \"\"\"Docstrings do not count as work.\"\"\"
    return {"limit": 10, "names": ("a", "b")}

def constructor(size):
    return Box(size, label="probe")

def repackage(a, b):
    return (a, b)

def decides(flag):
    if flag:
        return 1
    return 2

def computes(a):
    return a * 2

def keyed(a):
    return {"value": a}

def keyed_result(a):
    return {"value": a + 1}

def caller():
    return constant(), constructor(1), forwards(1, 2), constructor(2)

CALLBACKS = [decides]
"""


@pytest.fixture(scope="module")
def found(tmp_path_factory):
    app_copy = build_module(tmp_path_factory.mktemp("contribution"), SERVICE)
    append(app_copy, SERVICE, dedent(PROBES))
    project = Project(app_copy)
    try:
        contributions = classify(project)
    finally:
        project.close()
    prefix = "app.features.surveys.service."
    return {name.removeprefix(prefix): item for name, item in contributions.items() if name.startswith(prefix)}


@pytest.mark.parametrize(
    ("function", "expected"),
    [
        ("forwards", "forwards"),
        ("constant", "constant"),
        ("constructor", "constructor"),
        ("repackage", "repackage"),
        ("decides", "work"),
        ("computes", "work"),
        ("keyed", "repackage"),
        ("keyed_result", "work"),
        ("Box.__init__", "work"),
    ],
)
def test_kinds(found, function, expected):
    assert found[function].kind == expected


def test_size_is_the_returned_expression_on_one_line(found):
    assert found["constant"].size == len('{"limit": 10, "names": ("a", "b")}')
    assert found["decides"].size == 0  # work has no size


def test_callers_and_references(found):
    assert found["constant"].callers == ("app.features.surveys.service.caller",)
    assert len(found["constructor"].callers) == 2  # one entry per call site
    assert found["decides"].referenced and not found["decides"].callers
    assert not found["repackage"].callers
