"""The declarative architecture engine: each primitive, captures and validation."""

import pytest

pytest.importorskip("flowcheck")

from flowcheck import architecture as a  # noqa: E402
from flowcheck import constraints  # noqa: E402
from flowcheck.constraints import Constraint  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from support import append  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402


def evaluate(root, **spec):
    project = Project(root)
    found = constraints.evaluate(
        Constraint(**spec), project, constraints.edges(project)
    )
    return [
        (
            project.paths[project.module_of.get(h.location.path, "")]
            if h.location
            else project.paths[h.node.root().name],
            h.evidence,
        )
        for h in found
    ]


def files(found):
    return sorted({path for path, _ in found})


def test_patterns_capture_and_bind():
    assert a.capture(
        "app/features/surveys/schemas.py", "app/features/{feature}/schemas.py"
    ) == {"feature": "surveys"}
    assert a.capture("app/features/a/b/routes.py", "app/features/*/routes.py") is None
    assert a.matches("app/b.py", ["app/**/b.py"]) and a.matches(
        "app/x/y/b.py", ["app/**/b.py"]
    )
    assert a.matches(
        "app/features/x/service.py", ["app/features/**", "!app/features/*/routes.py"]
    )
    assert not a.matches(
        "app/features/x/routes.py", ["app/features/**", "!app/features/*/routes.py"]
    )
    values = {"feature": "surveys"}
    assert a.matches(
        "app/features/surveys/service.py", ["app/features/{feature}/**"], values
    )
    assert not a.matches(
        "app/features/health/service.py", ["app/features/{feature}/**"], values
    )


def test_consumer_counts_per_group(app_copy):
    spec = dict(target=("app/features/health/schemas.py",))
    existing = files(evaluate(app_copy, **spec, max_consumers=0))
    assert existing  # health's own modules import its schemas
    for module in ("app/api/errors.py", "app/core/errors.py"):
        append(
            app_copy, module, "from app.features.health.schemas import HealthStatus\n"
        )
    limit = len(existing) + 1
    found = evaluate(app_copy, **spec, max_consumers=limit)
    assert len(found) == 1  # only the consumer beyond the limit
    assert f"{limit + 1} consumers, at most {limit}" in found[0][1][1]
    # Grouped: each feature's routes counted separately.
    lonely = evaluate(
        app_copy,
        target=("app/features/{feature}/routes.py",),
        group_by="feature",
        min_consumers=10,
    )
    assert files(lonely) == [
        "app/features/health/routes.py",
        "app/features/surveys/routes.py",
    ]


def test_forbidden_consumers_and_allowed_dependencies(app_copy):
    found = evaluate(
        app_copy, target=("app/models/**",), forbidden_consumers=("app/api/**",)
    )
    assert found and all(path.startswith("app/api/") for path in files(found))
    narrow = evaluate(
        app_copy,
        target=("app/features/{feature}/service.py",),
        allowed_dependencies=("app/features/{feature}/**",),
    )
    assert "app/features/surveys/service.py" in files(narrow)  # it imports app/models
    assert (
        evaluate(
            app_copy,
            target=("app/features/{feature}/service.py",),
            allowed_dependencies=(
                "app/features/{feature}/**",
                "app/models/**",
                "app/core/**",
            ),
        )
        == []
    )


def test_transitive_dependencies_follow_import_chains(app_copy):
    spec = dict(
        target=("app/features/surveys/routes.py",),
        forbidden_dependencies=("app/database/**",),
    )
    assert evaluate(app_copy, **spec) == []  # no direct import
    append(
        app_copy, "app/features/surveys/schemas.py", "from app.database import config\n"
    )
    chained = evaluate(app_copy, **spec, transitive=True)
    assert chained and "app/features/surveys/schemas.py" in chained[0][1][1]


def test_exclude_and_type_checking(app_copy):
    (app_copy / "app/models/probe.py").write_text(
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from app.api import errors\n"
    )
    spec = dict(target=("app/models/**",), forbidden_dependencies=("app/api/**",))
    assert evaluate(app_copy, **spec) == []  # type-only imports never execute
    assert files(evaluate(app_copy, **spec, type_checking=True)) == [
        "app/models/probe.py"
    ]
    assert (
        evaluate(app_copy, **spec, type_checking=True, exclude=("app/models/probe.py",))
        == []
    )


@pytest.mark.parametrize(
    ("rule", "error"),
    [
        (
            {
                "id": "X",
                "severity": "error",
                "detection": "d",
                "message": "m",
                "suggestion": "s",
            },
            "at least one",
        ),
        (
            {
                "id": "X",
                "severity": "fatal",
                "detection": "d",
                "message": "m",
                "suggestion": "s",
                "constraint": [{"target": ["app/**"]}],
            },
            "severity",
        ),
        (
            {
                "id": "X",
                "severity": "error",
                "detection": "d",
                "message": "m",
                "suggestion": "s",
                "constraint": [{"target": ["app/**"], "colour": "red"}],
            },
            "unknown keys",
        ),
        (
            {
                "id": "X",
                "severity": "error",
                "detection": "d",
                "message": "m",
                "suggestion": "s",
                "constraint": [{"target": ["app/**"], "allowed_roles": ["route"]}],
            },
            "unknown roles",
        ),
        (
            {
                "id": "X",
                "severity": "error",
                "detection": "d",
                "message": "m",
                "suggestion": "s",
                "constraint": [{"target": ["app/**"], "group_by": "feature"}],
            },
            "not captured",
        ),
        (
            {
                "id": "X",
                "severity": "error",
                "detection": "d",
                "message": "m",
                "suggestion": "s",
                "constraint": [
                    {"target": ["app/features/{f}/**"], "require_roles": ["routes"]}
                ],
            },
            "needs group_by",
        ),
    ],
)
def test_invalid_declarations_are_rejected_with_their_place(rule, error):
    with pytest.raises(ValueError, match=error):
        constraints.load({"rule": [rule]})
