"""Timing must preserve analysis and measure work in generators and workers."""

import json
from threading import Barrier

import pytest

pytest.importorskip("flowcheck")

from flowcheck import engine, providers, timing  # noqa: E402
from flowcheck.cli import display, main, report  # noqa: E402
from flowcheck.project import Project  # noqa: E402
from flowcheck.registry import Rule  # noqa: E402
from flowcheck.sites import FunctionSite  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402
from test_flowcheck import git_app as git_app


def test_aggregates_elapsed_time_counts_and_maximum(monkeypatch):
    clock = iter([0.0, 1.0, 4.0, 5.0, 7.0, 8.0])
    monkeypatch.setattr(timing, "perf_counter", lambda: next(clock))
    with timing.collect(True) as measured, timing.snapshot("before"):
        with timing.measure("work"):
            pass
        with timing.measure("work"):
            pass
    assert measured is not None
    assert measured.to_dict() == {
        "total_seconds": 8.0,
        "measurements": [{"snapshot": "before", "category": "stage", "name": "work", "calls": 2, "total_seconds": 5.0, "max_seconds": 3.0}],
    }


def test_records_failures_and_restores_context():
    with timing.collect(True) as measured:
        with pytest.raises(ValueError, match="failed"), timing.snapshot("before"), timing.measure("failed"):
            raise ValueError("failed")
        with timing.measure("succeeded"):
            pass
    assert measured is not None
    rows = {row["name"]: row for row in measured.to_dict()["measurements"]}
    assert rows["failed"]["snapshot"] == "before"
    assert rows["succeeded"]["snapshot"] == "current"
    with timing.measure("outside"):
        pass
    assert len(measured.to_dict()["measurements"]) == 2


def test_disabled_timing_does_not_read_the_clock(monkeypatch):
    def unexpected():
        pytest.fail("timing was not enabled")

    monkeypatch.setattr(timing, "perf_counter", unexpected)

    @timing.timed("decorated")
    def work():
        return 42

    with timing.collect(False) as measured, timing.measure("work"):
        assert work() == 42
    assert measured is None


def test_engine_times_generator_execution_and_accumulates_invocations(tmp_path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").write_text("def first(): pass\ndef second(): pass\n")
    project = Project(tmp_path)
    monkeypatch.setattr(project.types, "prepare", lambda: None)
    clock = [0.0]
    monkeypatch.setattr(timing, "perf_counter", lambda: clock[0])
    rule = Rule("FF-R8-999", "R8", "warning", "message", "suggestion", "detection")

    @rule.check(FunctionSite)
    def work(site, ctx):
        # The work happens when iterated, even though it produces no findings.
        clock[0] += 2.0
        yield from ()

    with timing.collect(True) as measured:
        assert engine.run(project, rule.checks) == []
    assert measured is not None
    [check] = [row for row in measured.to_dict()["measurements"] if row["category"] == "check"]
    assert "FF-R8-999" in check["name"] and "work" in check["name"]
    assert (check["calls"], check["total_seconds"], check["max_seconds"]) == (2, 4.0, 2.0)


@pytest.mark.inferred_types
def test_check_json_and_text_preserve_findings(app_copy, capsys):
    plain, code = report(app_copy, "check", "HEAD", [])
    assert "timings" not in plain
    assert main(["check", "--root", str(app_copy), "--providers", "none", "--timings", "--format", "json"]) == code
    timed = json.loads(capsys.readouterr().out)
    timed.pop("repository_model")
    measured = timed.pop("timings")
    assert timed == json.loads(json.dumps(plain))
    assert measured["total_seconds"] > 0
    rows = measured["measurements"]
    assert all(row["snapshot"] == "current" and row["calls"] >= 1 for row in rows)
    assert [row["total_seconds"] for row in rows] == sorted((row["total_seconds"] for row in rows), reverse=True)
    assert {"project.build", "project.execution", "rules.run", "types.start", "types.query"} <= {row["name"] for row in rows}
    display({**timed, "timings": measured})
    text = capsys.readouterr().out
    assert "Timings:" in text and "Stages, slowest first:" in text and "Checks, slowest first:" in text
    assert "overlap" in text


@pytest.mark.inferred_types
def test_diff_workers_keep_snapshot_labels_and_remain_concurrent(git_app, monkeypatch):
    app_copy = git_app
    source = app_copy / "app/__init__.py"
    source.write_text(source.read_text() + "\n# changed snapshot\n")
    barrier = Barrier(2, timeout=20)

    def run(project):
        barrier.wait()  # each snapshot's provider must run concurrently
        return []

    monkeypatch.setitem(providers.PROVIDERS, "ruff", (run, lambda project, raw: raw))
    result, code = report(app_copy, "diff", "HEAD", ["ruff"], timings=True)
    assert code == 0 and not result["diagnostics"]["introduced"] and not result["diagnostics"]["resolved"]
    rows = result["timings"]["measurements"]
    for name in ("project.build", "rules.run", "provider.ruff.run", "provider.ruff.parse", "types.start", "git.snapshot", "report.metrics"):
        assert {row["snapshot"] for row in rows if row["name"] == name} == {"before", "after"}
    assert {row["snapshot"] for row in rows if row["category"] == "check"} == {"before", "after"}


def test_timings_are_displayed_for_commands_with_early_returns(capsys):
    assert main(["rules", "--timings"]) == 0
    assert "Timings:" in capsys.readouterr().out
    assert main(["rules", "--format", "json"]) == 0
    assert "timings" not in json.loads(capsys.readouterr().out)
