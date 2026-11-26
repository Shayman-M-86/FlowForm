"""`flowcheck visualize` embeds the analysis in one self-contained page."""

import json
import re

import pytest

pytest.importorskip("flowcheck")

from flowcheck.cli import main  # noqa: E402
from support import SERVICE, append  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402

DATA = re.compile(r'<script id="data" type="application/json">(.*?)</script>', re.S)


def test_visualize_embeds_contexts_graphs_and_findings(app_copy, tmp_path, capsys):
    append(app_copy, SERVICE, "def leftover():\n    return '</script>'\n")
    output = tmp_path / "graph.html"
    arguments = ["visualize", "--root", str(app_copy), "--providers", "none"]
    assert main([*arguments, "--output", str(output)]) == 0
    assert str(output) in capsys.readouterr().out

    page = output.read_text()
    embedded = DATA.search(page)
    assert embedded is not None
    data = json.loads(embedded.group(1))
    labels = {context["label"] for context in data["contexts"]}
    assert "GET /health/ready" in labels
    assert any(label.startswith("Startup") for label in labels)

    nodes = {node["id"]: node for node in data["execution"]["nodes"]}
    ready = next(c["id"] for c in data["contexts"] if c["label"] == "GET /health/ready")
    assert (
        data["execution"]["lifetimes"]["app.features.health.routes.readiness"][ready]
        == "request"
    )
    assert all(
        edge["source"] in nodes and edge["target"] in nodes
        for edge in data["execution"]["edges"]
    )

    modules = {node["id"] for node in data["modules"]["nodes"]}
    assert {"app.core.app", "app.features.surveys.service"} <= modules
    assert any(
        f["rule"] == "FF-R8-001" and f["symbol"] == "leftover" for f in data["findings"]
    )
    # Source text cannot close the data script early.
    assert page.count("</script>") == page.count("<script")
