"""Reading limits use the caller's interfaces; internal limits stay local."""

from textwrap import dedent

from flowcheck import hotspots, rules
from flowcheck.project import Project
from support import build_routes


def test_private_branches_and_working_depth_do_not_leak_into_endpoint_limits(tmp_path):
    root = build_routes(tmp_path)
    (root / "pyproject.toml").write_text("[tool.flowcheck.hotspots.functions]\ncognitive = 2\n[tool.flowcheck.hotspots.behaviours]\npaths = 3\n")
    source = dedent("""
        async def get_survey(project_id, survey_id):
            if project_id is None:
                return None
            result = insert(project_id)
            return decide(result)

        def insert(value):
            if value is None:
                return None
            return build(value)

        def build(value):
            if value is None:
                return None
            return check(value)

        def check(value):
            if value is None:
                return None
            return value

        def decide(value):
    """)
    source += "".join(f"    if value == {index}:\n        raise LookupError\n" for index in range(6))
    source += "    return value\n"
    (root / "app/features/surveys/service.py").write_text(source)
    project = Project(root)
    try:
        table = hotspots.report(project, [])
        endpoint = next(row for row in table["behaviours"] if row["name"].startswith("GET "))
        assert endpoint["metrics"]["paths"] == 2 and endpoint["raw_paths"] == 11
        assert endpoint["metrics"]["indirection"] == 1 and endpoint["raw_indirection"] == 4
        assert endpoint["metrics"]["cognitive"] == 1 and endpoint["raw_cognitive"] > 2
        assert endpoint["metrics"]["function_score"] == 4
        assert not endpoint["over"]
        assert endpoint["paths_detail"] == ["get_survey 2"]
        assert "decide 7" in endpoint["raw_paths_detail"]
        findings = rules.analyse(project, {"FF-C-002", "FF-C-004", "FF-C-007"})
        assert any(f.symbol == "decide" and f.rule in {"FF-C-002", "FF-C-004"} for f in findings)
        assert not any(f.rule == "FF-C-007" for f in findings)
    finally:
        project.close()
    # Decisions made by the endpoint itself still count, even when it calls
    # an encapsulated implementation afterwards.
    route = root / "app/features/surveys/routes.py"
    original = "    return await service.get_survey(project_id, survey_id)"
    branches = "".join(f"    if project_id == {index}:\n        raise LookupError\n" for index in range(6))
    route.write_text(route.read_text().replace(original, branches + original))
    project = Project(root)
    try:
        findings = rules.analyse(project, {"FF-C-007"})
        endpoint = next(f for f in findings if f.path == "app/features/surveys/routes.py")
        assert any("paths 8 (limit 3)" in text for text in endpoint.evidence)
        assert any("visible entry point" in text for text in endpoint.evidence)
    finally:
        project.close()


def test_private_forwarding_chains_still_trigger_the_score_limit(tmp_path):
    root = build_routes(tmp_path)
    source = "async def get_survey(project_id, survey_id):\n    return step0(project_id)\n"
    for index in range(10):
        result = f"step{index + 1}(value)" if index < 9 else "value"
        source += f"def step{index}(value):\n    return {result}\n"
    (root / "app/features/surveys/service.py").write_text(source)
    project = Project(root)
    try:
        rows = hotspots.report(project, [])
        endpoint = next(row for row in rows["behaviours"] if row["name"].startswith("GET "))
        assert endpoint["over"] == ["function_score"]
        assert endpoint["metrics"]["function_score"] == 11
        assert endpoint["nesting_penalty"] == 9
        findings = rules.analyse(project, {"FF-C-007"})
        assert any("function_score 11 (limit 10)" in text for finding in findings for text in finding.evidence)
    finally:
        project.close()


def test_app_factory_length_is_ungraded_but_other_functions_and_metrics_are_checked(tmp_path):
    root = build_routes(tmp_path)
    assignments = "".join(f"    part_{index} = {index}\n" for index in range(55))
    (root / "app/core/app.py").write_text(
        "from app.features.surveys.routes import router\n\ndef create_app():\n"
        + assignments
        + "    if part_0:\n        if part_1:\n            return part_2\n    return None\n"
        + "\ndef ordinary():\n"
        + assignments
        + "    return None\n"
    )
    (root / "pyproject.toml").write_text("[tool.flowcheck.hotspots.functions]\ncognitive = 2\n")
    project = Project(root)
    try:
        functions = {row["name"]: row for row in hotspots.report(project, [])["functions"]}
        factory = functions["app.core.app.create_app"]
        assert factory["metrics"]["lines"] > 50
        assert factory["ungraded"] == ["lines"]
        assert "lines" not in factory["over"] + factory["near"]
        assert "cognitive" in factory["over"]
        assert "lines" in functions["app.core.app.ordinary"]["over"]
        findings = rules.analyse(project, {"FF-C-002", "FF-C-004"})
        factory_findings = [f for f in findings if f.symbol == "create_app"]
        assert factory_findings
        assert all(not text.startswith("lines ") for finding in factory_findings for text in finding.evidence)
    finally:
        project.close()
