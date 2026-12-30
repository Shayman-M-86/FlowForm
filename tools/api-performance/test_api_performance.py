"""Offline safeguards against misleading or corrupted performance reports."""

import json
from pathlib import Path

import pytest
from api_performance.analysis import analyse_run, comparison
from api_performance.flamegraph import render_collapsed
from api_performance.profiles import sampler_command, sampler_diagnostics, validate_collapsed
from api_performance.runner import cleanup_run


def test_empty_or_corrupt_profiles_are_rejected_despite_successful_sampler_reads(tmp_path):
    diagnostics = sampler_diagnostics("Captured 900 samples in 9.00 seconds\nError rate: 0.00\n")
    assert diagnostics == {"reported_samples": 900, "error_rate_percent": 0.0}
    # The error rate is a percentage, not a fraction.
    assert sampler_diagnostics("\x1b[32mCaptured 1,234 samples\x1b[0m\nError rate: 0.50")["error_rate_percent"] == 0.5
    path = tmp_path / "profile.collapsed"
    for record in ["", "broken\n", "root;leaf -1\n", "root;;leaf 100\n", "root;bad\x00name 100\n", "root;bad\ufffdname 100\n"]:
        path.write_text(record)
        assert validate_collapsed(path)["valid"] is False, record


def test_self_samples_are_exclusive_and_inclusive_samples_overlap(tmp_path):
    path = tmp_path / "good.collapsed"
    path.write_text("tid:1;root;validate 75\ntid:1;root;encrypt 25\n")
    result = validate_collapsed(path)
    assert result["valid"]
    assert result["samples"] == 100
    assert sum(row["percent"] for row in result["top_self_samples"]) == 100
    assert next(row for row in result["top_inclusive_samples"] if row["frame"] == "root")["percent"] == 100


def test_tachyon_flags_respect_documented_cli_incompatibilities(tmp_path):
    command = sampler_command(123, tmp_path / "capture", 10, 100, "cpu")
    assert command[command.index("--mode") + 1] == "cpu"
    assert "--blocking" not in command, "the CPU filter is not combined with pausing the CPU"
    command = sampler_command(123, tmp_path / "capture", 10, 100, "async")
    assert "--blocking" in command and "--async-aware" in command
    assert command[command.index("--async-mode") + 1] == "running"
    assert "--collapsed" in command
    assert not {"--binary", "--native", "--mode"}.intersection(command)


def test_async_chart_preserves_recorded_stack_weights_and_escapes_script_text(tmp_path):
    source, destination = tmp_path / "profile.collapsed", tmp_path / "profile.html"
    source.write_text("root;validate 75\nroot;</script><script>unsafe 25\n")
    render_collapsed(source, destination)
    page = destination.read_text()
    data = json.loads(page.split("const root=", 1)[1].split(";\nconst ns", 1)[0])
    assert data["count"] == 100
    assert data["children"]["root"]["children"]["validate"]["count"] == 75
    assert "</script><script>unsafe" not in page


def test_cleanup_requires_a_valid_owned_run_identity(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"run_id": "some-other-project"}))
    with pytest.raises(ValueError, match="refusing cleanup"):
        cleanup_run(tmp_path)


def make_offline_run(output: Path):
    for directory in ("stages", "profiles"):
        (output / directory).mkdir(parents=True)
    manifest = {
        "revision": "test",
        "run_id": "0123456789ab",
        "options": {"operations": ["resolve"], "workers": 1, "profiler": "sampling", "allocations": False},
    }
    (output / "manifest.json").write_text(json.dumps(manifest))
    (output / "new-verification.json").write_text(json.dumps({"decrypted_answers_verified": 50}))
    for phase, rps in (("baseline-before", 100), ("sampling-cpu", 80), ("sampling-wall", 70), ("baseline-after", 110)):
        stage = {
            "task": {"id": phase + "-resolve", "phase": phase, "operation": "resolve"},
            "window": {"start_epoch": 0, "end_epoch": 10},
            "requests_per_second": rps,
            "units_per_second": rps,
            "request_latency": {"n": 100, "mean_ms": 2, "median_ms": 2, "p95_ms": 3, "p99_ms": 4},
            "error_count": 0,
            "client_cpu_cores": 0.5,
        }
        (output / "stages" / (phase + ".json")).write_text(json.dumps(stage))
    return manifest


def test_missing_profiles_do_not_become_a_successful_run(tmp_path):
    make_offline_run(tmp_path)
    result = analyse_run(tmp_path)
    assert not result["complete"]
    assert any("Missing worker sampling" in warning for warning in result["warnings"])
    assert {row["requests_per_second"] for row in result["baselines"]["resolve"]} == {100, 110}
    assert len(result["baselines"]["resolve"]) == 2


def test_offline_analysis_rejects_a_previously_valid_capture_that_is_now_empty(tmp_path):
    make_offline_run(tmp_path)
    path = tmp_path / "profiles/sampling-cpu-resolve-worker-1.json"
    path.write_text(
        json.dumps(
            {
                "stage": "sampling-cpu-resolve",
                "pid": 1,
                "mode": "cpu",
                "quality": {"valid": True, "problems": [], "samples": 100, "top_self_samples": [], "top_inclusive_samples": []},
            }
        )
    )
    path.with_suffix(".collapsed").write_text("")
    result = analyse_run(tmp_path)
    assert not result["complete"]
    assert not result["profiles"][0]["quality"]["valid"]
    assert "REJECTED" in (tmp_path / "report.html").read_text()


def test_comparison_reports_different_workloads_instead_of_claiming_equivalence():
    previous = {"manifest": {"options": {"fields": 50, "workers": 2}}, "baselines": {"resolve": [{"requests_per_second": 100}]}}
    current = {"manifest": {"options": {"fields": 200, "workers": 2}}, "baselines": {"resolve": [{"requests_per_second": 120}]}}
    result = comparison(current, previous)
    assert not result["comparable_configuration"]
    assert result["configuration_mismatches"] == ["fields"]


@pytest.mark.parametrize("mode", ["latency", "load"])
def test_profiling_is_opt_in_and_endpoint_selection_is_shared(mode, monkeypatch):
    import sys

    from api_performance import __main__ as cli
    from api_performance.runner import measurement_phases

    runs = []
    monkeypatch.setattr(cli, "run_latency", runs.append)
    monkeypatch.setattr(cli, "run_benchmark", runs.append)
    for extra in ([], ["--profile"]):
        monkeypatch.setattr(sys, "argv", ["profile-api", mode, "--operations", "resolve,save", "--survey", "mixed", *extra])
        cli.main()
    plain, profiled = runs
    assert plain.operations == profiled.operations == ["resolve", "save"]
    assert plain.survey == profiled.survey == "mixed"
    if mode == "load":
        assert measurement_phases(plain) == ["baseline-before", "baseline-after"]
        assert measurement_phases(profiled) == ["baseline-before", "sampling-gil", "sampling-async", "baseline-after"]
    else:
        assert not plain.profile and profiled.profile


def test_latency_setup_is_excluded_from_results():
    from types import SimpleNamespace

    import httpx
    from api_performance.latency import Bench, run_lifecycle

    requests = []

    def handler(request):
        requests.append(request.method)
        return httpx.Response(201 if request.method == "POST" else 200, json={"id": 1})

    options = SimpleNamespace(operations=["project-get"], fields=2, survey="mixed", samples=3, warmup=1, no_permission_cache=False)
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://benchmark.invalid") as client:
        bench = Bench(client, "user", options)
        run_lifecycle(bench)
    assert requests == ["POST", "GET", "GET", "GET", "GET"]
    assert list(bench.results) == ["project-get"]
    assert len(bench.results["project-get"]["samples"]) == 3


def test_mixed_and_text_surveys_are_distinct_workloads():
    from api_performance.support import survey_data

    assert [a["type"] for a in survey_data(3, "mixed")[1]] == ["string", "integer", "choice_set"]
    assert [a["type"] for a in survey_data(3, "text")[1]] == ["string"] * 3
    current = {"manifest": {"options": {"survey": "mixed"}}, "baselines": {}}
    previous = {"manifest": {"options": {"survey": "text"}}, "baselines": {}}
    assert comparison(current, previous)["configuration_mismatches"] == ["survey"]
