"""Path annotations follow actual router composition and effective metadata."""

from textwrap import dedent
from typing import Annotated

import msgspec
import pytest

pytest.importorskip("flowcheck")

from flowcheck import git  # noqa: E402
from flowcheck.cli import report  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.rules import analyse  # noqa: E402
from litestar import Litestar, get  # noqa: E402
from litestar.params import PathParameter  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402

ROUTES = "app/features/surveys/routes.py"
RULE = "FF-R5-005"


def route(root, project="PathDatabaseId", survey="PathDatabaseId", extra="", other=""):
    project_arg = "project_id" + (f": {project}" if project else "")
    survey_arg = "survey_id" + (f": {survey}" if survey else "")
    (root / ROUTES).write_text(
        dedent(f"""
        from typing import Annotated, TypeAlias
        from litestar import Router, get
        from litestar.params import FromPath, FromQuery, FromHeader, PathParameter, QueryParameter, SkipValidation
        from app.models.schema.types import DatabaseId, PathDatabaseId
        {extra}
        @get("/surveys/{{survey_id:int}}")
        async def example({project_arg}, {survey_arg}{other}) -> dict:
            return {{"project": project_id, "survey": survey_id}}
        router = Router("/projects/{{project_id:int}}", route_handlers=[example])
        """)
    )


def findings(root):
    return [item for item in analyse(Project(root)) if item.rule == RULE]


def test_actual_assignment_alias_and_mounted_router_prefix(app_copy):
    project = Project(app_copy)
    entry = next(
        item
        for item in project.execution().entries
        if item.phase == "handler" and item.source.path == ROUTES
    )
    assert entry.path == "/projects/{project_id:int}/surveys/{survey_id:int}"
    assert findings(app_copy) == []


@pytest.mark.parametrize(
    "project,survey,names",
    [
        ("int", "int", {"project_id", "survey_id"}),
        ("DatabaseId", "PathDatabaseId", {"project_id"}),
        ("PathDatabaseId", "DatabaseId", {"survey_id"}),
        ("FromQuery[int]", "PathDatabaseId", {"project_id"}),
        ("FromHeader[int]", "PathDatabaseId", {"project_id"}),
        ("PathDatabaseId", "Annotated[int, QueryParameter(gt=0)]", {"survey_id"}),
        (None, "PathDatabaseId", {"project_id"}),
        ("SkipValidation[PathDatabaseId]", "PathDatabaseId", {"project_id"}),
        ("FromPath[SkipValidation[int]]", "PathDatabaseId", {"project_id"}),
    ],
)
def test_missing_wrong_or_disabled_path_metadata(app_copy, project, survey, names):
    route(app_copy, project, survey)
    found = findings(app_copy)
    assert len(found) == len(names)
    assert {
        name for item in found for name in names if f"'{name}'" in item.message
    } == names
    assert all(
        item.severity == "error" and item.confidence == "confirmed" for item in found
    )
    assert all(
        item.path == ROUTES and "Mounted path: /projects/" in item.evidence[0]
        for item in found
    )
    assert len({(item.line, item.column) for item in found}) == len(names)
    if project == "SkipValidation[PathDatabaseId]":
        assert "SkipValidation" in found[0].message


@pytest.mark.parametrize(
    "hint,extra",
    [
        ("FromPath[int]", ""),
        ("FromPath[DatabaseId]", ""),
        ("Annotated[int, PathParameter(gt=0)]", ""),
        ("PathDatabaseId", ""),
        ("Alias", "Alias = PathDatabaseId"),
        ("Alias", "Alias: TypeAlias = Annotated[DatabaseId, PathParameter(gt=0)]"),
        ("Annotated[int, marker]", "marker = PathParameter(gt=0)"),
        ("Alias", "Alias = FromPath[int]"),
        ('"PathDatabaseId"', ""),
        ('"FromPath[int]"', ""),
        (
            "A[int, P(gt=0)]",
            "from typing_extensions import Annotated as A; from litestar.params import PathParameter as P",
        ),
    ],
)
def test_effective_forms_are_accepted_without_name_matching(app_copy, hint, extra):
    route(app_copy, hint, hint, extra)
    assert findings(app_copy) == []


def test_misleading_path_name_is_not_a_marker(app_copy):
    route(app_copy, "PathId", "PathId", "PathId = int")
    assert len(findings(app_copy)) == 2


@pytest.mark.parametrize(
    "hint,extra",
    [
        ("PathParameter(gt=0)", ""),
        ("Alias", "Alias = PathParameter(gt=0)"),
        ('Annotated[int, "PathParameter(gt=0)"]', ""),
        ("Annotated[int, FromPath[int]]", ""),
        ("Annotated[int, PathDatabaseId]", ""),
    ],
)
def test_type_expressions_and_strings_are_not_metadata_instances(app_copy, hint, extra):
    route(app_copy, hint, hint, extra)
    assert len(findings(app_copy)) == 2


def test_named_type_alias_hides_native_metadata(app_copy):
    route(
        app_copy,
        "NamedPathId",
        "NamedPathId",
        "type NamedPathId = Annotated[DatabaseId, PathParameter(gt=0)]",
    )
    found = findings(app_copy)
    assert len(found) == 2
    assert all("hidden inside a named 'type' alias" in item.message for item in found)


def test_query_parameters_and_service_arguments_are_outside_scope(app_copy):
    route(app_copy, other=", limit: int = 20")
    service = app_copy / "app/features/surveys/service.py"
    service.write_text(
        service.read_text()
        + "\ndef helper(project_id: int, survey_id: int):\n    return project_id\n"
    )
    assert findings(app_copy) == []


def test_unconsumed_url_slots_and_unmounted_handlers_need_no_annotations(app_copy):
    (app_copy / ROUTES).write_text(
        dedent("""
        from litestar import Router, get
        @get("/{unused:int}")
        async def mounted() -> dict:
            return {}
        @get("/unmounted/{value:int}")
        async def unmounted(value: int) -> dict:
            return {}
        router = Router("/projects/{project_id:int}", route_handlers=[mounted])
    """)
    )
    assert findings(app_copy) == []


def test_alias_import_reexport_and_keyword_only_argument(app_copy):
    (app_copy / "app/api/path_types.py").write_text(
        "from app.models.schema.types import PathDatabaseId as PathId\n"
    )
    route(app_copy, "PathId", "PathId", "from app.api.path_types import PathId")
    source = (
        (app_copy / ROUTES)
        .read_text()
        .replace("async def example(project_id:", "async def example(*, project_id:")
    )
    (app_copy / ROUTES).write_text(source)
    assert findings(app_copy) == []
    (app_copy / "app/api/path_types.py").write_text("PathId = int\n")
    assert len(findings(app_copy)) == 2


def test_alias_cycle_does_not_claim_valid_metadata(app_copy):
    route(app_copy, "First", "PathDatabaseId", "First = Second; Second = First")
    assert len(findings(app_copy)) == 1


def test_git_alias_changes_affect_unchanged_routes_and_resolve_findings(app_copy):
    file = app_copy / "app/api/path_types.py"
    good = "from typing import Annotated\nfrom litestar.params import PathParameter\nfrom app.models.schema.types import DatabaseId\nPathId = Annotated[DatabaseId, PathParameter(gt=0)]\n"
    file.write_text(good)
    route(app_copy, "PathId", "PathId", "from app.api.path_types import PathId")
    git.git(app_copy, "add", "app")
    git.git(
        app_copy,
        "-c",
        "user.name=Flowcheck Tests",
        "-c",
        "user.email=flowcheck@example.test",
        "commit",
        "-qm",
        "path annotations",
    )
    file.write_text("PathId = int\n")
    result, code = report(app_copy, "diff", "HEAD", [])
    introduced = [d for d in result["diagnostics"]["introduced"] if d["rule"] == RULE]
    assert len(introduced) == 2 and code == 1
    assert all(d["path"] == ROUTES for d in introduced)
    assert ROUTES not in result["changed_paths"] and ROUTES in result["scope"]
    git.git(app_copy, "add", "app")
    git.git(
        app_copy,
        "-c",
        "user.name=Flowcheck Tests",
        "-c",
        "user.email=flowcheck@example.test",
        "commit",
        "-qm",
        "broken alias",
    )
    file.write_text(good)
    result, _ = report(app_copy, "diff", "HEAD", [])
    assert len([d for d in result["diagnostics"]["resolved"] if d["rule"] == RULE]) == 2
    assert not [d for d in result["diagnostics"]["introduced"] if d["rule"] == RULE]


def test_rule_is_available_to_project_policy(app_copy):
    route(app_copy, "int", "int")
    (app_copy / "pyproject.toml").write_text(
        '[tool.flowcheck]\nignore = ["FF-R5-005"]\n'
    )
    result, _ = report(app_copy, "check", "HEAD", [])
    assert not [d for d in result["diagnostics"] if d["rule"] == RULE]


type _NamedPathId = Annotated[int, PathParameter(gt=0)]
_AssignedPathId = Annotated[int, PathParameter(gt=0)]


def test_installed_litestar_behavior_matches_the_metadata_model():
    @get("/assigned/{value:int}")
    async def assigned(value: _AssignedPathId) -> dict:
        return {"value": value}

    @get("/named/{value:int}")
    async def named(value: _NamedPathId) -> dict:
        return {"value": value}

    Litestar(route_handlers=[assigned, named], openapi_config=None, logging_config=None)
    # Exercise the actual signature validator, without a client thread portal.
    with pytest.raises(msgspec.ValidationError):
        msgspec.convert({"value": 0}, type=assigned.signature_model)
    # Signature models are generated per handler, so read fields generically.
    accepted = msgspec.convert({"value": 1}, type=assigned.signature_model)
    assert msgspec.structs.asdict(accepted)["value"] == 1
    accepted = msgspec.convert({"value": 0}, type=named.signature_model)
    assert msgspec.structs.asdict(accepted)["value"] == 0
