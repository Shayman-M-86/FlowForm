"""Encapsulation improves reading, without hiding implementation workload."""

from textwrap import dedent

from flowcheck import hotspots, rules
from flowcheck.project import Project
from support import build_routes


def test_private_decisions_remain_graded_while_working_depth_uses_interfaces(tmp_path):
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
    source += "".join(f"    if value == {index}:\n        return value\n" for index in range(6))
    source += "    return value\n"
    (root / "app/features/surveys/service.py").write_text(source)
    project = Project(root)
    try:
        table = hotspots.report(project, [])
        endpoint = next(row for row in table["behaviours"] if row["name"].startswith("GET "))
        assert endpoint["metrics"]["paths"] == endpoint["raw_paths"] == 11
        assert endpoint["visible_paths"] == 2
        assert endpoint["metrics"]["indirection"] == 1 and endpoint["raw_indirection"] == 4
        assert endpoint["metrics"]["cognitive"] == endpoint["raw_cognitive"] > 2
        assert endpoint["visible_cognitive"] == 1
        assert endpoint["metrics"]["function_score"] == 4
        assert endpoint["over"] == ["paths"]
        assert "get_survey 2" in endpoint["paths_detail"]
        assert "decide 7" in endpoint["raw_paths_detail"]
        findings = rules.analyse(project, {"FF-C-002", "FF-C-004", "FF-C-007"})
        assert any(f.symbol == "decide" and f.rule in {"FF-C-002", "FF-C-004"} for f in findings)
        assert any(f.rule == "FF-C-007" for f in findings)
    finally:
        project.close()
    # Decisions made by the endpoint itself still count, even when it calls
    # an encapsulated implementation afterwards.
    route = root / "app/features/surveys/routes.py"
    original = "    return await service.get_survey(project_id, survey_id)"
    branches = "".join(f"    if project_id == {index}:\n        return None\n" for index in range(6))
    route.write_text(route.read_text().replace(original, branches + original))
    project = Project(root)
    try:
        findings = rules.analyse(project, {"FF-C-007"})
        endpoint = next(f for f in findings if f.path == "app/features/surveys/routes.py")
        assert any("paths 17 (limit 3)" in text for text in endpoint.evidence)
        assert any("operation's implementation" in text for text in endpoint.evidence)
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
        assert set(endpoint["over"]) == {"function_score", "delegation"}
        assert endpoint["metrics"]["function_score"] == 11
        assert endpoint["nesting_penalty"] == 9
        findings = rules.analyse(project, {"FF-C-007"})
        assert any("function_score 11 (limit 10)" in text for finding in findings for text in finding.evidence)
    finally:
        project.close()


def test_fanning_out_behavioural_branches_does_not_remove_the_complexity_finding(tmp_path):
    root = build_routes(tmp_path)
    blocks = ["".join(f"    if project_id == {3 * index + case}:\n        return project_id\n" for case in range(3)) for index in range(6)]
    inline = "async def get_survey(project_id, survey_id):\n" + "".join(blocks) + "    return survey_id\n"
    extracted = (
        "async def get_survey(project_id, survey_id):\n"
        + "".join(f"    step_{index}(project_id)\n" for index in range(6))
        + "    return survey_id\n\n"
        + "\n".join(f"def step_{index}(project_id):\n{block}" for index, block in enumerate(blocks))
    )
    measurements = []
    for source in (inline, extracted):
        (root / "app/features/surveys/service.py").write_text(source)
        project = Project(root)
        try:
            row = next(row for row in hotspots.report(project, [])["behaviours"] if row["name"].startswith("GET "))
            measurements.append((row["metrics"]["cognitive"], row["metrics"]["paths"]))
            assert row["actionable"]
            assert any(f.rule == "FF-C-007" for f in rules.analyse(project, {"FF-C-007"}))
        finally:
            project.close()
    assert measurements == [(18, 19), (18, 19)]


def test_moderate_transaction_workflows_are_allowed_inline_or_extracted(tmp_path):
    root = build_routes(tmp_path)
    checks = (
        "    if version is None:\n        raise LookupError\n"
        "    if version.status != 'draft':\n        raise ValueError\n"
        "    if version.content is None:\n        raise RuntimeError\n"
    )
    inline = (
        "async def get_survey(session, version):\n    async with session.begin():\n"
        + "\n".join("    " + line for line in checks.splitlines())
        + "\n        await session.flush()\n        await session.flush()\n        await session.flush()\n        await session.flush()\n        return version\n"
    )
    extracted = (
        "async def get_survey(session, version):\n    async with session.begin():\n"
        "        version = check_publishable(version)\n        await session.flush()\n        await session.flush()\n"
        "        await session.flush()\n        await session.flush()\n        return version\n\n"
        "def check_publishable(version):\n" + checks + "    return version\n"
    )
    for source in (inline, extracted):
        (root / "app/features/surveys/service.py").write_text(source)
        project = Project(root)
        try:
            operation = project.facts.hotspots["functions"]["app.features.surveys.service.get_survey"]
            assert operation["metrics"]["shape"] == 7
            assert operation["over"] == []
            assert not rules.analyse(project, {"FF-C-002", "FF-C-004", "FF-C-006", "FF-C-007"})
        finally:
            project.close()


def test_extracting_transaction_guards_does_not_improve_file_shape(tmp_path):
    root = build_routes(tmp_path)
    (root / "pyproject.toml").write_text("[tool.flowcheck.hotspots.files]\nshape = 5\n")
    operation = (
        "async def get_survey(session, link_id):\n"
        "    async with session.begin():\n"
        "        row = await session.find(link_id)\n"
        "        if row is None:\n            raise LookupError\n"
        "        deleted = await session.delete(link_id)\n"
        "        if not deleted:\n            raise LookupError\n"
        "        return row\n"
    )
    extracted = operation.replace("        if row is None:\n            raise LookupError\n", "        row = found(row)\n").replace(
        "        if not deleted:\n            raise LookupError\n", "        check_deleted(deleted)\n"
    ) + (
        "\ndef found(row):\n    if row is None:\n        raise LookupError\n    return row\n"
        "\ndef check_deleted(deleted):\n    if not deleted:\n        raise LookupError\n"
    )
    measurements = []
    for source in (operation, extracted):
        (root / "app/features/surveys/service.py").write_text(source)
        project = Project(root)
        try:
            table = project.facts.hotspots
            file = table["files"]["app/features/surveys/service.py"]
            assert file["over"] == ["shape"] and not file["actionable"]
            route = next(row for name, row in table["behaviours"].items() if name.startswith("GET "))
            measurements.append((file["metrics"]["shape"], route["metrics"]["paths"]))
            findings = rules.analyse(project, {"FF-C-002", "FF-C-003", "FF-C-004", "FF-C-005", "FF-R1-002"})
            assert {finding.rule for finding in findings} == ({"FF-R1-002"} if source == extracted else set())
            if source == extracted:
                assert {finding.symbol for finding in findings} == {"found", "check_deleted"}
        finally:
            project.close()
    assert measurements[0] == measurements[1]


def test_many_tiny_helpers_cost_more_than_a_few_substantive_ones(tmp_path):
    root = build_routes(tmp_path)
    for count, substantive in ((1, False), (8, False), (3, True)):
        source = "async def get_survey(project_id, survey_id):\n"
        source += "".join(f"    step_{index}(project_id)\n" for index in range(count)) + "    return survey_id\n"
        for index in range(count):
            source += f"\ndef step_{index}(value):\n"
            if substantive:
                source += "    if value is None:\n        raise LookupError\n    if value.status != 'draft':\n        raise ValueError\n"
                source += "    if value.content is None:\n        raise RuntimeError\n"
            source += "    return value\n"
        (root / "app/features/surveys/service.py").write_text(source)
        project = Project(root)
        try:
            report = hotspots.report(project, [])
            implementation = next(row for row in report["functions"] if row["name"] == "app.features.surveys.service.get_survey")
            assert implementation["actionable"] == (count == 8)
            if count == 8:
                assert implementation["metrics"]["delegation"] == 8
                assert "step_0" in implementation["explanations"]["delegation"]
            if substantive:
                assert implementation["metrics"]["delegation"] == 1
        finally:
            project.close()


def test_app_factory_token_size_is_ungraded_but_other_functions_and_metrics_are_checked(tmp_path):
    root = build_routes(tmp_path)
    assignments = "".join(f"    part_{index} = {index}\n" for index in range(120))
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
        assert factory["metrics"]["tokens"] > 300
        assert factory["ungraded"] == ["tokens"]
        assert "tokens" not in factory["over"] + factory["near"]
        assert "cognitive" in factory["over"]
        assert "tokens" in functions["app.core.app.ordinary"]["over"]
        findings = rules.analyse(project, {"FF-C-002", "FF-C-004"})
        factory_findings = [f for f in findings if f.symbol == "create_app"]
        assert factory_findings
        assert all(not text.startswith("tokens ") for finding in factory_findings for text in finding.evidence)
    finally:
        project.close()


def test_validation_stays_visible_inline_and_behind_helpers(tmp_path):
    root = build_routes(tmp_path)
    checks = "".join(f"    if project_id == {index}:\n        raise ValueError\n" for index in range(18))
    inline = "async def get_survey(project_id, survey_id):\n" + checks + "    return survey_id\n"
    extracted = "async def get_survey(project_id, survey_id):\n    check(project_id)\n    return survey_id\n\ndef check(project_id):\n" + checks
    for source in (inline, extracted):
        (root / "app/features/surveys/service.py").write_text(source)
        project = Project(root)
        try:
            row = next(row for row in hotspots.report(project, [])["behaviours"] if row["name"].startswith("GET "))
            assert row["metrics"]["validation"] == row["raw_cognitive"] == 18
            assert row["raw_paths"] == 19
            assert row["metrics"]["cognitive"] == 0 and row["metrics"]["paths"] == 1
            assert not row["actionable"]
        finally:
            project.close()
