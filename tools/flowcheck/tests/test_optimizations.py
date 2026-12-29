"""Snapshot-scoped reuse and negative proofs must preserve analysis coverage."""

import sys
from pathlib import Path
from threading import Event

import pytest

pytest.importorskip("flowcheck")

from flowcheck import cli, egraph, providers, rules  # noqa: E402
from flowcheck.failure_model import universe  # noqa: E402
from flowcheck.graphs import Graphs  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402
from test_flowcheck import git_app as git_app


@pytest.fixture
def tiny(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/__init__.py").write_text("")
    return tmp_path


def test_static_hierarchy_resolves_external_reexports_without_importing(tiny, monkeypatch):
    dependency = tiny / "external"
    dependency.mkdir()
    (dependency / "__init__.py").write_text("from .base import Plain as Export, Failure as Error\nraise AssertionError('imported')\n")
    (dependency / "base.py").write_text(
        "from typing import Generic, TypeVar\nT = TypeVar('T')\n"
        "class Plain(Generic[T]):\n    def inherited(self): pass\n"
        "class Failure(Exception): pass\n"
    )
    (tiny / "app/__init__.py").write_text(
        "from external import Export, Error\n"
        "class Model(Export[int]):\n    def own(self): pass\n    def inherited(self): pass\n"
        "class Fault(Error): pass\n"
    )
    monkeypatch.syspath_prepend(str(tiny))
    project = Project(tiny)
    assert project.hierarchy.non_exception("app.Model") is True
    assert project.hierarchy.non_exception("app.Fault") is False
    assert project.hierarchy.may_override("app.Model", "own") is False
    assert project.hierarchy.may_override("app.Model", "inherited") is True
    assert "external" not in sys.modules
    with project.activate():
        assert "app.Fault" in universe(project)


def test_unknown_and_dynamic_bases_require_original_inference(tiny):
    (tiny / "app/__init__.py").write_text(
        "class Parent(Exception): pass\n"
        "def choose(): return Parent\n"
        "class Dynamic(choose()): pass\n"
        "class Factory:\n    def __class_getitem__(cls, item): return Parent\n"
        "class Subscripted(Factory[int]): pass\n"
    )
    project = Project(tiny)
    assert project.hierarchy.non_exception("app.Dynamic") is None
    assert project.hierarchy.non_exception("app.Subscripted") is None
    assert project.hierarchy.may_override("app.Dynamic", "hook") is None
    with project.activate():
        assert "app.Dynamic" in universe(project)


def test_ambiguous_imports_and_custom_class_decorators_fall_back(tiny, monkeypatch):
    (tiny / "foreign.py").write_text(
        "from missing import *\n"
        "class Maybe(object): pass\n"
        "@decorate\nclass Decorated: pass\n"
        "if flag:\n    class Base: pass\nelse:\n    class Base(Exception): pass\n"
    )
    monkeypatch.syspath_prepend(str(tiny))
    (tiny / "app/__init__.py").write_text("from foreign import Maybe, Decorated, Base\nclass Child(Maybe, Decorated, Base): pass\n")
    project = Project(tiny)
    assert project.hierarchy.non_exception("app.Child") is None
    assert project.hierarchy.may_override("app.Child", "hook") is None


def test_fact_reuse_is_per_snapshot_and_shared_with_reports(app_copy, monkeypatch):
    runs = 0
    original = egraph.analyse

    def counted(*args):
        nonlocal runs
        runs += 1
        return original(*args)

    monkeypatch.setattr(egraph, "analyse", counted)
    project = Project(app_copy)
    try:
        findings = rules.analyse(project)
        before = runs
        assert before == len(project.functions)
        assert project.facts.graph is project.facts.graph
        cli.hotspots.report(project, findings)
        cli.behaviour.measure(project, findings)
        assert runs == before
        assert Project(app_copy).facts is not project.facts
    finally:
        project.close()


def test_providers_start_before_project_construction(app_copy, monkeypatch, focused_cli):
    focused_cli()
    started = Event()
    original = cli.Project

    def provider(root):
        assert isinstance(root, Path)
        started.set()
        return []

    def project(root):
        assert started.wait(5), "provider waited for project construction"
        return original(root)

    monkeypatch.setitem(providers.PROVIDERS, "ruff", (provider, lambda project, raw: raw))
    monkeypatch.setattr(cli, "Project", project)
    cli.report(app_copy, "check", "HEAD", ["ruff"])


def test_identical_diff_reuses_analysis_but_changed_config_does_not(git_app, monkeypatch, focused_cli):
    focused_cli()
    app_copy = git_app
    roots = []

    def provider(root):
        roots.append(root)
        return []

    monkeypatch.setitem(providers.PROVIDERS, "ruff", (provider, lambda project, raw: raw))
    result, code = cli.report(app_copy, "diff", "HEAD", ["ruff"], timings=True)
    assert len(roots) == 1 and code == 0 and result["scope"] == []
    assert not any(result["diagnostics"].values())
    assert result["semantic_analysis"]["before"] == result["semantic_analysis"]["after"]
    assert any(row["name"] == "analysis.reused" for row in result["timings"]["measurements"])
    (app_copy / "pyproject.toml").write_text("[tool.flowcheck.hotspots]\ncategories = 4\n")
    roots.clear()
    cli.report(app_copy, "diff", "HEAD", ["ruff"])
    assert len(roots) == 2


def test_distinct_snapshot_inference_uses_each_projects_imports(tiny):
    (tiny / "app/base.py").write_text("class Parent(Exception): pass\n")
    (tiny / "app/__init__.py").write_text("from app.base import Parent\nclass Child(Parent): pass\n")
    before = Project(tiny)
    (tiny / "app/base.py").write_text("class Parent: pass\n")
    after = Project(tiny)
    with before.activate():
        assert "app.Child" in universe(before)
    with after.activate():
        assert "app.Child" not in universe(after)
    assert Graphs(before, before.execution()) is not Graphs(after, after.execution())
