"""Abstraction contribution: what each function adds, and who calls it."""

from textwrap import dedent

import pytest
from astroid import extract_node

pytest.importorskip("flowcheck")

from flowcheck.contribution import classify, substance  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.rules import analyse  # noqa: E402
from flowcheck.size import measure  # noqa: E402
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
    assert found["constant"].size == measure('{"limit": 10, "names": ("a", "b")}').characters
    assert found["decides"].size == 0  # work has no size


def test_callers_and_references(found):
    assert found["constant"].callers == ("app.features.surveys.service.caller",)
    assert len(found["constructor"].callers) == 2  # one entry per call site
    assert found["decides"].referenced and not found["decides"].callers
    assert not found["repackage"].callers


def test_substance_ignores_signatures_docstrings_and_formatting():
    compact = extract_node('def check(value):\n    if value.status != "draft":\n        raise ValueError\n')
    documented = extract_node('''
        def check(value: AReallyLongAnnotation) -> AnotherLongAnnotation:
            """A long explanation that does not add executable work."""
            # Neither do comments.
            if (
                value.status != "draft"
            ):
                raise ValueError
    ''')
    assert substance(compact) == substance(documented)
    assert substance(compact)[1] == 1


def test_substantive_and_reused_helpers_have_lower_reading_cost(tmp_path):
    root = build_module(tmp_path, SERVICE)
    append(
        root,
        SERVICE,
        dedent("""
        def found(version):
            if version is None:
                raise LookupError
            return version

        def check_draft(version):
            if version.status != "draft":
                raise ValueError

        async def check_survey(session, project_id, survey_id):
            if not await repository.survey_exists(session, project_id, survey_id):
                raise LookupError

        def check_publishable(version):
            if version is None:
                raise LookupError
            if version.status != "draft":
                raise ValueError
            if version.content is None:
                raise RuntimeError
            return version

        def check_archivable(version):
            if version is None:
                raise LookupError
            if version.status == "archived":
                raise ValueError
            return version

        def read(role):
            return RoleRead.model_validate({
                "id": role.id,
                "project_id": role.project_id,
                "name": role.name,
                "description": role.description,
                "permissions": sorted(permission.name for permission in role.permissions),
                "created_at": role.created_at,
            })

        def first(version, role):
            check_draft(version)
            check_publishable(version)
            check_archivable(version)
            return found(version), read(role)

        def second(version, role):
            return found(version), read(role)

        def third(version, role):
            return found(version), read(role)

        async def list_members(session, project_id, survey_id):
            await check_survey(session, project_id, survey_id)
            return await repository.list_assignments(session, project_id, survey_id)
    """),
    )
    project = Project(root)
    try:
        profiles = classify(project)
        tiny = profiles["app.features.surveys.service.check_draft"]
        repeated = profiles["app.features.surveys.service.found"]
        publish = profiles["app.features.surveys.service.check_publishable"]
        archive = profiles["app.features.surveys.service.check_archivable"]
        conversion = profiles["app.features.surveys.service.read"]
        assert tiny.steps == repeated.steps == 1
        assert publish.steps == 3 and archive.steps == 2
        assert len(publish.callers) == len(archive.callers) == 1
        assert len(repeated.callers) == len(conversion.callers) == 3
        assert tiny.delegation_cost > archive.delegation_cost > publish.delegation_cost
        assert tiny.delegation_cost > repeated.delegation_cost > conversion.delegation_cost
        assert conversion.body_size > publish.body_size > tiny.body_size
        findings = analyse(project, {"FF-R1-002"})
        assert {finding.symbol for finding in findings} == {"check_draft", "check_survey"}
        draft = next(finding for finding in findings if finding.symbol == "check_draft")
        assert any("reading cost 1.00" in item for item in draft.evidence)
    finally:
        project.close()


def test_callback_contract_has_no_implementation_delegation_cost(found):
    assert found["decides"].delegation_cost == 0


def test_isolated_helper_warning_respects_body_size_and_architectural_boundaries(tmp_path):
    root = build_module(tmp_path, SERVICE)
    append(
        root,
        SERVICE,
        dedent("""
        def externally_called(value):
            if value is None:
                raise LookupError
            return value

        def substantial(value):
            return Result.model_validate({
                "identifier": value.id,
                "display_name": value.name,
                "project_identifier": value.project_id,
                "description": value.description,
                "permissions": value.permissions,
                "created_timestamp": value.created_at,
            })

        def caller(value):
            return substantial(value)
    """),
    )
    (root / "app/consumer.py").write_text(
        "from app.features.surveys.service import externally_called\ndef consumer(value):\n    return externally_called(value)\n"
    )
    project = Project(root)
    try:
        profile = classify(project)["app.features.surveys.service.substantial"]
        assert profile.steps == 1 and len(profile.callers) == 1
        assert profile.body_size > 120
        assert not analyse(project, {"FF-R1-002"})
    finally:
        project.close()
