"""Offline safeguards against misleading or corrupted performance reports."""

import json
from pathlib import Path

import pytest

from scripts.api_performance.analysis import analyse_run, comparison
from scripts.api_performance.flamegraph import render_collapsed
from scripts.api_performance.profiles import sampler_command, sampler_diagnostics, validate_collapsed
from scripts.api_performance.runner import cleanup_run


def test_empty_profile_is_rejected_despite_successful_sampler_reads(tmp_path):
    path = tmp_path / "empty.collapsed"
    path.write_text("")
    diagnostics = sampler_diagnostics("Captured 900 samples in 9.00 seconds\nError rate: 0.00\n")
    assert diagnostics == {"reported_samples": 900, "error_rate_percent": 0.0}
    assert validate_collapsed(path)["valid"] is False


@pytest.mark.parametrize("record", ["broken", "root;leaf -1", "root;;leaf 100", "root;bad\x00name 100", "root;bad\ufffdname 100"])
def test_corrupt_stack_records_are_rejected(tmp_path, record):
    path = tmp_path / "corrupt.collapsed"
    path.write_text(record + "\n")
    assert not validate_collapsed(path)["valid"]


def test_self_samples_are_exclusive_and_inclusive_samples_overlap(tmp_path):
    path = tmp_path / "good.collapsed"
    path.write_text("tid:1;root;validate 75\ntid:1;root;encrypt 25\n")
    result = validate_collapsed(path)
    assert result["valid"]
    assert result["samples"] == 100
    assert sum(row["percent"] for row in result["top_self_samples"]) == 100
    assert next(row for row in result["top_inclusive_samples"] if row["frame"] == "root")["percent"] == 100


def test_sampler_error_rate_is_a_percentage_not_a_fraction():
    assert sampler_diagnostics("\x1b[32mCaptured 1,234 samples\x1b[0m\nError rate: 0.50")["error_rate_percent"] == 0.5


def test_tachyon_cpu_filter_is_not_combined_with_pausing_the_cpu(tmp_path):
    command = sampler_command(123, tmp_path / "capture", 10, 100, "cpu")
    assert command[command.index("--mode") + 1] == "cpu"
    assert "--blocking" not in command


def test_tachyon_async_flags_respect_documented_cli_incompatibilities(tmp_path):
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
