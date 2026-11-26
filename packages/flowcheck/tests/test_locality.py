"""Import locality is a measurement: distances, chains and comparisons."""

import json

import pytest

pytest.importorskip("flowcheck")

from flowcheck.cli import main  # noqa: E402
from flowcheck.locality import distance  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402


@pytest.mark.parametrize(
    ("importer", "imported", "steps"),
    [
        ("app/core/app.py", "app/core/container.py", 0),  # same directory
        ("app/api/routers.py", "app/api/guards/guard.py", 1),  # child directory
        ("app/api/guards/guard.py", "app/api/errors.py", 1),  # parent directory
        ("app/api/routers.py", "app/core/app.py", 2),  # sibling directory
        ("app/api/routers.py", "app/features/surveys/routes.py", 3),
    ],
)
def test_distance_counts_directory_steps(importer, imported, steps):
    assert distance(importer, imported) == steps
    assert distance(imported, importer) == steps


def test_locality_command_reports_chains_from_the_composition_root(app_copy, capsys):
    assert main(["locality", "--root", str(app_copy), "--format", "json"]) == 0
    result = json.loads(capsys.readouterr().out)
    routes = result["composition"]["app/features/surveys/routes.py"]
    assert routes == {
        "distance": 5,
        "chain": [
            "app/core/app.py",
            "app/api/routers.py",
            "app/features/surveys/routes.py",
        ],
    }
    consumers = result["consumers"]["app/features/surveys/routes.py"]
    assert "app/api/routers.py" in consumers
    metrics = result["metrics"]
    assert metrics["internal_imports"] == len(result["imports"])
    assert metrics["import_distance_total"] == sum(
        i["distance"] for i in result["imports"]
    )
    assert metrics["cross_domain_imports"] == sum(
        i["cross_domain"] for i in result["imports"]
    )
