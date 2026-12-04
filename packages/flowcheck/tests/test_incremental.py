"""Persistent revisions must agree with full checks, including failure recovery."""

import json
import sqlite3
from dataclasses import replace

import pytest
from flowcheck import cli, engine, incremental, registry, repository
from flowcheck.registry import Rule
from support import SERVICE, build_routes

RULES = frozenset({"FF-M-001", "FF-C-001"})


@pytest.fixture
def root(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/__init__.py").write_text("")
    (tmp_path / "app/a.py").write_text("from __future__ import annotations\ndef first(): return 1\n")
    (tmp_path / "app/b.py").write_text("def second(): return 2\n")
    return tmp_path


def check(root, *, full=False, only=RULES, selected=(), analyse=None, render=None):
    result, code = incremental.check(root, list(selected), analyse or cli.analyse_all, render or cli.check_result, full=full, only=only)
    statistics = result.pop("repository_model")
    # JSON is the public result: source-backed tuples and restored lists agree.
    return json.loads(json.dumps(result)), code, statistics


def rows(root, sql):
    with sqlite3.connect(root / ".flowcheck/index.sqlite") as db:
        return db.execute(sql).fetchall()


def assert_full_equivalent(root, incremental_result, **options):
    rebuilt = check(root, full=True, **options)
    assert incremental_result[:2] == rebuilt[:2]
    assert rebuilt[2]["rebuilt"] and not rebuilt[2]["report_reused"]


def test_unchanged_revision_needs_no_parsing_rules_or_providers(root, monkeypatch):
    first = check(root)
    assert first[0]["diagnostics"] and first[2]["rebuilt"]

    def unexpected(*args, **kwargs):
        pytest.fail("unchanged inputs must restore the completed model")

    monkeypatch.setattr(repository, "extract", unexpected)
    second = check(root, analyse=unexpected)
    assert first[:2] == second[:2]
    assert second[2]["report_reused"] and second[2]["rules_evaluated"] == 0


def test_only_changed_file_rules_run_and_unchanged_violations_remain(root, monkeypatch):
    check(root)
    (root / "app/b.py").write_text("def second(): return 3\n")
    extracted, scopes = [], []
    extract, run = repository.extract, engine.run

    def counted_extract(repository_root, path):
        extracted.append(path)
        return extract(repository_root, path)

    def counted_run(project, checks=None, paths=None):
        scopes.append(paths)
        return run(project, checks, paths)

    monkeypatch.setattr(repository, "extract", counted_extract)
    monkeypatch.setattr(engine, "run", counted_run)
    after = check(root)
    assert extracted == ["app/b.py"]
    assert scopes == [{"FF-C-001": {"app/b.py"}, "FF-M-001": {"app/b.py"}}]
    assert after[2]["changed_files"] == 1 and after[2]["results_reused"] == 4
    assert any(f["path"] == "app/a.py" for f in after[0]["diagnostics"])
    assert_full_equivalent(root, after)


def test_import_graph_is_restored_for_body_changes_and_replaced_for_import_changes(root, monkeypatch):
    consumer = root / "app/consumer.py"
    consumer.write_text("import app.a\ndef value(): return 1\n")
    check(root)
    original = cli.Project
    restored = []

    def project(path, **kwargs):
        restored.append(kwargs["model"].import_graph() is not None)
        return original(path, **kwargs)

    monkeypatch.setattr(cli, "Project", project)
    consumer.write_text("import app.a\ndef value(): return 2\n")
    check(root)
    assert restored == [True]
    consumer.write_text("import app.b\ndef value(): return 2\n")
    after = check(root)
    assert restored == [True, False]
    imports = rows(root, "SELECT source, target FROM imports WHERE source='app.consumer'")
    assert ("app.consumer", "app.b") in imports and ("app.consumer", "app.a") not in imports
    assert_full_equivalent(root, after)


def test_additions_deletions_renames_and_new_cycles_are_not_stale(root):
    check(root, only=None)
    (root / "app/a.py").rename(root / "app/renamed.py")
    (root / "app/b.py").unlink()
    (root / "app/new.py").write_text("import app.renamed\n")
    (root / "app/renamed.py").write_text("from __future__ import annotations\nimport app.new\n")
    after = check(root, only=None)
    assert after[2]["deleted_files"] == 2 and after[2]["changed_files"] == 2
    assert not any(f["path"] in {"app/a.py", "app/b.py"} for f in after[0]["diagnostics"])
    assert any(f["rule"] == "FF-R3-006" for f in after[0]["diagnostics"])
    assert {row[0] for row in rows(root, "SELECT path FROM files")} == {"app/__init__.py", "app/new.py", "app/renamed.py"}
    assert_full_equivalent(root, after, only=None)


def test_changed_callee_rechecks_transitive_unchanged_consumers(tmp_path):
    root = build_routes(tmp_path)
    service = root / SERVICE
    service.write_text(service.read_text() + "\nfrom app.capabilities.probe import second\ndef first(data): return second(data)\n")
    callee = root / "app/capabilities/probe.py"
    callee.write_text("def second(data): return str(data)\n")
    only = frozenset({"FF-R1-001"})
    check(root, only=only)
    callee.write_text("def second(data): return third(data)\ndef third(data): return str(data)\n")
    after = check(root, only=only)
    assert any(f["rule"] == "FF-R1-001" and f["path"] == SERVICE for f in after[0]["diagnostics"])
    assert_full_equivalent(root, after, only=only)


@pytest.mark.parametrize("change", ["configuration", "environment", "dependency"])
def test_non_source_inputs_invalidate_results(root, monkeypatch, change):
    check(root)
    if change == "configuration":
        (root / "pyproject.toml").write_text('[tool.flowcheck]\nignore = ["FF-M-001"]\n')
    elif change == "environment":
        original = repository.environment
        monkeypatch.setattr(repository, "environment", lambda path: original(path) + ":new-interpreter-or-package")
    else:
        dependency = root / "dependency.py"
        dependency.write_text("before")
        with sqlite3.connect(root / ".flowcheck/index.sqlite") as db:
            db.execute("INSERT OR REPLACE INTO dependencies VALUES (?, ?)", (str(dependency), repository.file_digest(dependency)))
        dependency.write_text("after")
    after = check(root)
    assert after[2]["rebuilt"] and not after[2]["report_reused"]
    assert check(root)[2]["report_reused"]
    if change == "configuration":
        assert not after[0]["diagnostics"]
    assert_full_equivalent(root, after)


def test_syntax_and_analysis_failures_roll_back_a_complete_revision(root):
    before = check(root)
    stored = rows(root, "SELECT * FROM files ORDER BY path")
    source = root / "app/a.py"
    original = source.read_text()
    source.write_text("def broken(:\n")
    with pytest.raises(ValueError, match="a.py"):
        check(root)
    assert rows(root, "SELECT * FROM files ORDER BY path") == stored
    source.write_text(original + "\ndef extra(): return 1\n")

    def failed(*args, **kwargs):
        raise RuntimeError("analyser failed")

    with pytest.raises(RuntimeError, match="analyser failed"):
        check(root, analyse=failed)
    assert rows(root, "SELECT * FROM files ORDER BY path") == stored
    source.write_text(original)
    assert check(root)[:2] == before[:2]


def test_sources_changed_during_analysis_are_not_published(root):
    check(root)
    stored = rows(root, "SELECT * FROM files ORDER BY path")
    (root / "app/b.py").write_text("def second(): return 3\n")

    def changed(project, findings, suppressed, selected):
        result = cli.check_result(project, findings, suppressed, selected)
        (root / "app/b.py").write_text("def second(): return 4\n")
        return result

    with pytest.raises(ValueError, match="inputs changed"):
        check(root, render=changed)
    assert rows(root, "SELECT * FROM files ORDER BY path") == stored
    assert_full_equivalent(root, check(root))


def test_reader_sees_previous_revision_until_commit(root):
    check(root)
    before = rows(root, "SELECT * FROM files ORDER BY path")
    (root / "app/b.py").write_text("def second(): return 9\n")
    with repository.RepositoryModel(root):
        assert rows(root, "SELECT * FROM files ORDER BY path") == before
    assert rows(root, "SELECT * FROM files ORDER BY path") == before
    assert_full_equivalent(root, check(root))


def test_model_contains_structured_facts_and_never_source_or_asts(tmp_path):
    root = build_routes(tmp_path)
    secret_comment = "UNIQUE_SOURCE_COMMENT_NEVER_STORED_IN_THE_MODEL"
    path = root / SERVICE
    path.write_text(path.read_text() + f"\n# {secret_comment}\n")
    check(root)
    assert rows(root, "SELECT name FROM symbols WHERE name LIKE '%get_survey'")
    assert rows(root, "SELECT target FROM relationships WHERE target LIKE '%get_survey'")
    stored = dict(rows(root, "SELECT kind, value FROM facts"))
    assert {"execution", "metrics", "contracts", "import_modules"} <= stored.keys()
    assert secret_comment.encode() not in (root / ".flowcheck/index.sqlite").read_bytes()


def test_old_call_relationships_are_replaced_when_the_target_changes(tmp_path):
    root = build_routes(tmp_path)
    check(root)
    caller = "app.features.surveys.routes.get_survey"
    original = "app.features.surveys.service.get_survey"
    assert (caller, original) in rows(root, "SELECT source, target FROM relationships")
    service = root / SERVICE
    service.write_text(service.read_text() + "\nasync def replacement(project_id, survey_id): return None\n")
    route = root / "app/features/surveys/routes.py"
    route.write_text(route.read_text().replace("service.get_survey(", "service.replacement("))
    after = check(root)
    edges = rows(root, "SELECT source, target FROM relationships")
    assert (caller, original) not in edges
    assert (caller, "app.features.surveys.service.replacement") in edges
    assert_full_equivalent(root, after)


def test_schema_and_corruption_can_be_rebuilt_without_losing_findings(root):
    before = check(root)
    with sqlite3.connect(root / ".flowcheck/index.sqlite") as db:
        db.execute("PRAGMA user_version=0")
    assert check(root)[:2] == before[:2]
    (root / ".flowcheck/index.sqlite").write_bytes(b"not a sqlite database")
    with pytest.raises(ValueError, match="index"):
        check(root)
    assert check(root, full=True)[:2] == before[:2]


def test_report_selections_and_provider_failures_do_not_share_results(root, monkeypatch):
    first = check(root)
    other = check(root, only=frozenset({"FF-C-001"}))
    assert first[0]["diagnostics"] and not other[0]["diagnostics"]
    runs = []

    def provider(path):
        runs.append(path)
        return []

    monkeypatch.setitem(cli.providers.PROVIDERS, "ruff", (provider, lambda project, raw: raw))
    check(root, selected=["ruff"])
    check(root, selected=["ruff"])
    assert runs == [root]
    (root / "app/b.py").write_text("def second(): return 11\n")

    def failed(path):
        raise ValueError("provider failure")

    monkeypatch.setitem(cli.providers.PROVIDERS, "ruff", (failed, lambda project, raw: raw))
    with pytest.raises(ValueError, match="provider failure"):
        check(root, selected=["ruff"])


def test_replacing_a_rule_implementation_invalidates_its_cached_results(root, monkeypatch):
    before = check(root)
    assert before[0]["diagnostics"]
    rule = registry.rules()["FF-M-001"]

    def no_findings(site, ctx):
        return ()

    monkeypatch.setattr(rule, "checks", [replace(rule.checks[0], function=no_findings)])
    after = check(root)
    assert after[2]["rebuilt"] and not after[0]["diagnostics"]
    assert_full_equivalent(root, after)


def test_cli_restores_and_forces_rebuild(root, capsys):
    args = ["check", "--root", str(root), "--providers", "none", "--format", "json"]
    assert cli.main(args) in {0, 1}
    first = json.loads(capsys.readouterr().out)
    assert cli.main(args) in {0, 1}
    warm = json.loads(capsys.readouterr().out)
    assert warm.pop("repository_model")["report_reused"]
    first.pop("repository_model")
    assert first == warm
    assert cli.main([*args, "--full"]) in {0, 1}
    rebuilt = json.loads(capsys.readouterr().out)
    assert rebuilt.pop("repository_model")["rebuilt"]
    assert rebuilt == first


@pytest.mark.parametrize("inputs", [("unknown",), ()])
def test_rule_dependencies_reject_ambiguous_contracts(inputs):
    with pytest.raises(ValueError, match="invalid rule inputs"):
        Rule("test", None, "warning", "m", "s", "d", inputs=inputs)
    with pytest.raises(ValueError, match="file scope"):
        Rule("test", None, "warning", "m", "s", "d", inputs=("source",))
