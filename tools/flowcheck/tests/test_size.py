"""Size judgments follow syntax, independent of layout and name spelling."""

from textwrap import dedent

from flowcheck import hotspots, rules
from flowcheck.project import Project
from flowcheck.size import measure
from support import build_routes


def test_size_ignores_layout_comments_docstrings_and_optional_parentheses():
    compact = 'def build(value):\n    return {"value": value, "text": "a # literal"}\n'
    expanded = '''
        # This is documentation, not code size.
        """Module documentation."""

        def build(
            value,
        ):
            """Function documentation."""

            return (
                {
                    "value": value,  # an inline comment
                    "text": "a # literal",
                }
            )
    '''
    assert measure(compact) == measure(expanded)
    assert measure('"""Only documentation."""\n\n# comment\n').tokens == 0


def test_longer_identifiers_and_literal_contents_do_not_increase_token_size():
    short = measure('def f(x):\n    return x + "a"\n')
    descriptive = measure('def survey_title(survey_version):\n    return survey_version + "a descriptive label"\n')
    assert short.tokens == descriptive.tokens
    assert short.characters < descriptive.characters
    assert measure('value = "# text"').tokens == measure('value = "text"').tokens
    assert measure('value = """first\n\nsecond"""').tokens == measure('value = "first second"').tokens


def test_nested_documentation_is_ignored():
    bare = 'class Survey:\n    def title(self):\n        return "survey"\n'
    documented = '''
        class Survey:
            """Class documentation."""
            def title(self):
                """Method documentation."""
                return "survey"
    '''
    assert measure(bare) == measure(documented)
    assert measure('def placeholder():\n    """Documentation."""\n') == measure("def placeholder():\n    pass\n")


def test_rule_metrics_are_invariant_to_layout_documentation_and_descriptive_names(tmp_path):
    root = build_routes(tmp_path)
    source = dedent("""
        def check_version(payload):
            if payload.status != "draft":
                raise ValueError

        class Reader:
            def read(self, payload):
                return {"identifier": payload.id, "title": payload.title}

        async def get_survey(project_id, survey_id):
            check_version(project_id)
            return Reader().read(survey_id)
    """)
    target = root / "app/features/surveys/service.py"
    expanded = '"""Module documentation."""\n' + source
    expanded = expanded.replace("    if ", '    """Additional function documentation."""\n\n    if ', 1)
    expanded = expanded.replace("class Reader:\n", 'class Reader:\n    """Class documentation."""\n')
    expanded = expanded.replace('return {"identifier":', 'return {\n                "identifier":').replace(
        ', "title":', ',\n                "title":'
    )
    expanded = expanded.replace("\n", "\n\n# explanatory comment\n")
    snapshots = []
    for text in (source, expanded, expanded.replace("payload", "survey_version_with_a_descriptive_name")):
        target.write_text(text)
        project = Project(root)
        try:
            table = hotspots.report(project, [])
            snapshots.append(
                {
                    unit: {
                        row["name"]: {key: row[key] for key in ("metrics", "over", "near", "load", "signals", "actionable", "hotspot")}
                        for row in table[unit]
                    }
                    for unit in ("functions", "files", "classes", "behaviours")
                }
            )
            selected = {"FF-R1-002", "FF-C-002", "FF-C-003", "FF-C-004", "FF-C-005", "FF-C-006", "FF-C-007", "FF-C-011", "FF-C-012"}
            findings = rules.analyse(project, selected)
            assert any(finding.rule == "FF-R1-002" and finding.symbol == "check_version" for finding in findings)
        finally:
            project.close()
    assert snapshots[0] == snapshots[1] == snapshots[2]
