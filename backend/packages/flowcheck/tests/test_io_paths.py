"""External path views reuse classification and preserve branch alternatives."""

from textwrap import dedent

from flowcheck import io_paths
from flowcheck.project import Project
from support import build_routes


def scenario(tmp_path, source):
    root = build_routes(tmp_path)
    (root / "app/features/surveys/repository.py").write_text("def read(value):\n    return value\n")
    directory = root / "app/integrations"
    directory.mkdir(exist_ok=True)
    (directory / "__init__.py").touch()
    (directory / "remote.py").write_text("def send(value):\n    return value\n")
    (root / "app/features/surveys/service.py").write_text(
        "from app.features.surveys import repository\nfrom app.integrations import remote\n" + dedent(source)
    )
    return Project(root)


def test_branching_helpers_produce_ordered_boundary_sequences_and_counts(tmp_path):
    project = scenario(
        tmp_path,
        """
        async def get_survey(project_id, survey_id):
            first = repository.read(project_id)
            return deliver(first, survey_id)

        def deliver(first, survey_id):
            if survey_id:
                repository.read(survey_id)
            return remote.send(first)
    """,
    )
    try:
        rows = io_paths.routes(project)
        row = next(row for row in rows if row["symbol"].endswith("routes.get_survey"))
        assert row["complete"], row["notes"]
        assert {(path["database"], path["external"], path["exit"]) for path in row["paths"]} == {(1, 1, "EXIT"), (2, 1, "EXIT")}
        assert {tuple(step["resource"] for step in path["steps"]) for path in row["paths"]} == {
            ("database", "external"),
            ("database", "database", "external"),
        }
        assert any("survey_id = true" in guard for path in row["paths"] for conditions in path["conditions"] for guard in conditions)
        assert "[2 DB, 1 external]" in row["text"]
        assert row["start_line"] <= row["line"] <= row["end_line"]
        source = (project.root / row["file"]).read_text().splitlines()
        assert "def get_survey(" in source[row["line"] - 1]
        assert source[row["start_line"] - 1].lstrip().startswith("@")
        # Repository/API wrappers are boundaries, even if their bodies contain
        # unknown code. The view never descends into them or a library.
        assert all("repository.read" in step["target"] or "remote.send" in step["target"] for path in row["paths"] for step in path["steps"])
    finally:
        project.close()


def test_explicit_failure_in_helper_stops_the_callers_success_path(tmp_path):
    project = scenario(
        tmp_path,
        """
        async def get_survey(project_id, survey_id):
            validate(project_id)
            return remote.send(survey_id)
        def validate(value):
            if value is None:
                raise ValueError
    """,
    )
    try:
        row = io_paths.Paths(project).summary("app.features.surveys.service.get_survey")
        assert {(path["external"], path["exit"]) for path in row["paths"]} == {(0, "RAISE"), (1, "EXIT")}
    finally:
        project.close()


def test_loops_recursion_and_unknown_calls_are_explicitly_partial(tmp_path):
    project = scenario(
        tmp_path,
        """
        async def get_survey(project_id, survey_id):
            for value in project_id:
                repository.read(value)
            opaque(survey_id)
            return remote.send(survey_id)
    """,
    )
    try:
        row = io_paths.Paths(project).summary("app.features.surveys.service.get_survey")
        assert not row["complete"]
        assert any("Loop repetition" in note for note in row["notes"])
        assert any("Unexpanded call" in note for note in row["notes"])
        assert {path["external"] for path in row["paths"]} == {1}
        assert {path["database"] for path in row["paths"]} == {0, 1}
        assert any(step["resource"] == "unknown" for path in row["paths"] for step in path["steps"])
    finally:
        project.close()


def test_path_budgets_are_marked_and_expression_calls_are_not_falsely_serialized(tmp_path, monkeypatch):
    project = scenario(
        tmp_path,
        """
        async def get_survey(project_id, survey_id):
            return repository.read(project_id) if survey_id else remote.send(survey_id)
    """,
    )
    try:
        row = io_paths.Paths(project).summary("app.features.surveys.service.get_survey")
        assert not row["complete"] and any("expression calls" in note for note in row["notes"])
        assert not any(path["database"] and path["external"] for path in row["paths"])
        monkeypatch.setattr(io_paths, "MAX_VISITS", 1)
        bounded = io_paths.Paths(project).summary("app.features.surveys.service.get_survey")
        assert not bounded["complete"] and any("budget" in note for note in bounded["notes"])
    finally:
        project.close()


def test_nested_call_arguments_run_before_the_outer_boundary(tmp_path):
    project = scenario(
        tmp_path,
        """
        async def get_survey(project_id, survey_id):
            return remote.send(repository.read(project_id))
    """,
    )
    try:
        row = io_paths.Paths(project).summary("app.features.surveys.service.get_survey")
        assert row["complete"]
        assert [[step["resource"] for step in path["steps"]] for path in row["paths"]] == [["database", "external"]]
    finally:
        project.close()


def test_explicit_helper_failure_can_enter_the_callers_handler(tmp_path):
    project = scenario(
        tmp_path,
        """
        async def get_survey(project_id, survey_id):
            try:
                checked(project_id)
            except ValueError:
                return remote.send(survey_id)
            return None
        def checked(value):
            if value is None:
                raise ValueError
            repository.read(value)
    """,
    )
    try:
        row = io_paths.Paths(project).summary("app.features.surveys.service.get_survey")
        assert {(1, 0, "EXIT"), (0, 1, "EXIT")} <= {(path["database"], path["external"], path["exit"]) for path in row["paths"]}
        assert not row["complete"] and any("Exception dispatch" in note for note in row["notes"])
    finally:
        project.close()


def test_recursive_application_calls_are_bounded(tmp_path):
    project = scenario(
        tmp_path,
        """
        async def get_survey(project_id, survey_id):
            return recurse(project_id)
        def recurse(value):
            repository.read(value)
            return recurse(value)
    """,
    )
    try:
        row = io_paths.Paths(project).summary("app.features.surveys.service.get_survey")
        assert not row["complete"]
        assert any("Recursion" in note for note in row["notes"])
        assert {path["exit"] for path in row["paths"]} == {"bounded"}
    finally:
        project.close()
