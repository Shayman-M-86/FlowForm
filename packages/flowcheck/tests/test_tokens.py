"""Semantic-token snapshots add up at every level and need no symbol index."""

import json
from textwrap import dedent

import pytest
from flowcheck import query
from flowcheck.size import measure

SERVICE = dedent('''\
    """Module documentation does not count."""
    import os


    def plain(value):
        """Neither does this."""
        return value + 1  # nor this


    class Store:
        """Or this."""

        limit = 3

        @staticmethod
        def read(key):
            return os.environ[key]

        def write(self, key, value):
            def inner():
                return value
            return inner()
''')


@pytest.fixture
def root(tmp_path):
    (tmp_path / "app/features").mkdir(parents=True)
    (tmp_path / "app/__init__.py").write_text('"""Only documentation."""\n')
    (tmp_path / "app/features/__init__.py").write_text("")
    (tmp_path / "app/features/service.py").write_text(SERVICE)
    (tmp_path / "app/main.py").write_text("from app.features.service import plain\n\nplain(1)\n")
    (tmp_path / "app/__pycache__").mkdir()
    (tmp_path / "app/__pycache__/ignored.py").write_text("x = 1\n")
    return tmp_path


def run(root, *words) -> tuple[dict, query.Index]:
    args = query.parser().parse_args(["--root", str(root), *words])
    index = query.Index(root)
    try:
        data, _ = query.token_counts(index, args)
        return data, index
    finally:
        index.close()


def test_the_app_total_is_the_sum_of_its_entries_and_matches_size(root):
    data, index = run(root, "tokens")
    service, main = measure(SERVICE).tokens, measure((root / "app/main.py").read_text()).tokens
    assert data["tokens"] == service + main and data["target"]["files"] == 4
    assert {row["name"]: row["tokens"] for row in data["breakdown"]} == {"app/features": service, "app/main.py": main, "app/__init__.py": 0}
    assert "project" not in index.__dict__  # path targets never build the symbol index


def test_by_file_lists_every_file_and_any_directory_can_be_counted(root):
    data, _ = run(root, "tokens", "app/features/", "--by-file")
    assert [row["name"] for row in data["breakdown"]] == ["app/features/service.py", "app/features/__init__.py"]
    whole, _ = run(root, "tokens", ".")
    assert whole["tokens"] == run(root, "tokens")[0]["tokens"]


def test_a_file_breaks_down_into_its_definitions_and_the_rest(root):
    data, _ = run(root, "tokens", "app/features/service.py")
    rows = {row["name"]: row for row in data["breakdown"]}
    assert list(rows) == ["plain", "Store", "(module level)"]
    assert rows["plain"]["tokens"] == measure("def plain(value):\n    return value + 1\n").tokens
    assert sum(row["tokens"] for row in rows.values()) == data["tokens"]


def test_a_line_or_a_name_selects_the_innermost_definition(root):
    by_line, _ = run(root, "tokens", "app/features/service.py:15")  # the decorator line
    assert by_line["target"]["name"] == "app/features/service.py:Store.read"
    assert by_line["target"]["kind"] == "method" and by_line["target"]["line"] == 15
    store, _ = run(root, "tokens", "app/features/service.py:14")
    assert [row["name"] for row in store["breakdown"]] == ["Store.read", "Store.write", "(own body)"]
    assert sum(row["tokens"] for row in store["breakdown"]) == store["tokens"]
    by_name, index = run(root, "tokens", "Store.write")
    assert by_name["target"]["name"] == "app/features/service.py:Store.write"
    assert [row["name"] for row in by_name["breakdown"]] == ["Store.write.inner", "(own body)"]


def test_missing_targets_are_errors(root, capsys):
    assert query.main(["--root", str(root), "--json", "tokens", "app/missing.py"]) == 2
    assert "not a file" in json.loads(capsys.readouterr().out)["error"]
    (root / "app/broken.py").write_text("def broken(:\n")
    assert query.main(["--root", str(root), "--json", "tokens"]) == 2
    assert "app/broken.py" in json.loads(capsys.readouterr().out)["error"]
