"""Offline analysis: baseline capacity and diagnostic profiles stay separate."""

import csv
import html
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

from .profiles import validate_collapsed


def counters(text: str) -> dict[str, int]:
    return {parts[0]: int(parts[1]) for line in text.splitlines() if len(parts := line.split()) == 2 and parts[1].isdigit()}


def utilisation(output: Path, stage: dict) -> dict:
    start, end = (stage["window"][key] for key in ("start_epoch", "end_epoch"))
    workers: list[dict[str, Any]] = []
    for path in output.glob("worker-*.jsonl"):
        points = [json.loads(line) for line in path.read_text().splitlines() if line]
        selected = [row for row in points if start + 1 <= row["epoch"] <= end]
        if len(selected) < 2:
            continue
        first, last = selected[0], selected[-1]
        elapsed = last["epoch"] - first["epoch"]
        metrics: dict[str, dict[str, float]] = defaultdict(lambda: {"n": 0, "sum_ms": 0, "max_ms": 0})
        peaks = {}
        for point in selected:
            for name, value in point["metrics"].items():
                metrics[name]["n"] += value["n"]
                metrics[name]["sum_ms"] += value["sum_ms"]
                metrics[name]["max_ms"] = max(metrics[name]["max_ms"], value.get("max_ms", 0))
            for name, value in point["peaks"].items():
                peaks[name] = max(peaks.get(name, 0), value)
        for value in metrics.values():
            value["mean_ms"] = value["sum_ms"] / max(1, value["n"])
        before, after = (counters(point["cgroup"]["cpu.stat"]) for point in (first, last))
        periods = after.get("nr_periods", 0) - before.get("nr_periods", 0)
        memory_before, memory_after = (counters(point["cgroup"].get("memory.events", "")) for point in (first, last))
        workers.append(
            {
                "pid": first["pid"],
                "cpu_percent": 100 * (last["process_cpu_seconds"] - first["process_cpu_seconds"]) / elapsed,
                "cgroup_throttled_seconds_per_wall_second": (after.get("throttled_usec", 0) - before.get("throttled_usec", 0)) / 1e6 / elapsed,
                "throttled_period_percent": 100 * (after.get("nr_throttled", 0) - before.get("nr_throttled", 0)) / max(1, periods),
                "peak_container_memory_bytes": max(int(point["cgroup"].get("memory.current", "0")) for point in selected),
                "memory_limit_events": memory_after.get("max", 0) - memory_before.get("max", 0),
                "pool_peaks": peaks,
                "metrics": dict(metrics),
            }
        )
    return {"workers": workers, "cpu_ms_per_request_estimate": sum(w["cpu_percent"] for w in workers) * 10 / max(1, stage["requests_per_second"])}


def comparison(current: dict, previous: dict) -> dict:
    keys = ("survey", "fields", "concurrency", "workers", "client_processes", "cpus", "memory", "operations")
    mismatches = [key for key in keys if current["manifest"]["options"].get(key) != previous["manifest"]["options"].get(key)]
    changes = {}
    for operation, rows in current["baselines"].items():
        if operation in previous.get("baselines", {}):
            now = mean(row["requests_per_second"] for row in rows)
            then = mean(row["requests_per_second"] for row in previous["baselines"][operation])
            changes[operation] = {"previous_mean_rps": then, "current_mean_rps": now, "change_percent": (now / then - 1) * 100}
    return {"configuration_mismatches": mismatches, "comparable_configuration": not mismatches, "operations": changes}


def analyse_run(output: Path, compare: Path | None = None) -> dict:
    manifest = json.loads((output / "manifest.json").read_text())
    stages, baselines = [], {}
    warnings = []
    for path in sorted((output / "stages").glob("*.json")):
        stage = json.loads(path.read_text())
        row = {key: value for key, value in stage.items() if not key.startswith("raw_")}
        row["utilisation"] = utilisation(output, stage)
        stages.append(row)
        if row["task"]["phase"].startswith("baseline") and not row["error_count"]:
            baselines.setdefault(row["task"]["operation"], []).append(row)
        if row["error_count"]:
            warnings.append(f"{row['task']['id']}: HTTP failures; not a passing capacity result")
        if row["client_cpu_cores"] >= 3.6:
            warnings.append(f"{row['task']['id']}: load generator near its four-core limit; measured rate may be a lower bound")
        if any(w["memory_limit_events"] for w in row["utilisation"]["workers"]):
            warnings.append(f"{row['task']['id']}: container memory limit reached; timings affected by memory pressure")
    profiles = []
    for path in sorted((output / "profiles").glob("*.json")):
        if path.name.startswith("calibration-"):
            continue
        profile = json.loads(path.read_text())
        profile["metadata_file"] = str(path.relative_to(output))
        if "quality" in profile:
            # Independently revalidate offline; changed/corrupt stack files must
            # never retain a previously recorded valid status.
            collapsed = path.with_suffix(".collapsed")
            if collapsed.exists():
                try:
                    check = validate_collapsed(collapsed)
                except (ValueError, OSError) as error:
                    check = {"valid": False, "problems": [f"Unreadable profile: {error}"]}
                if not check["valid"]:
                    profile["quality"]["valid"] = False
                    profile["quality"]["problems"].extend(check["problems"])
            else:
                profile["quality"]["valid"] = False
                profile["quality"]["problems"].append("Missing collapsed-stack file")
            if not profile["quality"]["valid"]:
                warnings.append(f"{path.name}: Sampling capture rejected: {'; '.join(profile['quality']['problems'])}")
            else:
                profile["flamegraph_file"] = str(path.with_suffix(".html").relative_to(output))
        warnings.extend(f"{path.name}: {warning}" for warning in profile.get("quality", {}).get("warnings", []))
        profiles.append(profile)
    for row in stages:
        operation = row["task"]["operation"]
        if row["task"]["phase"].startswith("sampling-") and operation in baselines:
            control = mean(item["requests_per_second"] for item in baselines[operation])
            row["observed_rps_change_vs_baseline_percent"] = (row["requests_per_second"] / control - 1) * 100
    verification_path = output / "new-verification.json"
    if not verification_path.exists():
        warnings.append("Persistence/decryption verification did not complete")
    modes = manifest["options"].get("sampling_modes", ["cpu", "wall"])
    expected = len(manifest["options"]["operations"]) * (
        2 + len(modes) * int(manifest["options"]["profiler"] != "none") + int(manifest["options"]["allocations"])
    )
    if len(stages) != expected:
        warnings.append(f"Incomplete run: found {len(stages)} stages; expected {expected}")
    per_pass = len(manifest["options"]["operations"]) * manifest["options"]["workers"]
    expected_cpu = len(modes) * per_pass if manifest["options"]["profiler"] != "none" else 0
    expected_allocations = per_pass if manifest["options"]["allocations"] else 0
    cpu_profiles = [profile for profile in profiles if "quality" in profile]
    allocation_profiles = [profile for profile in profiles if "quality" not in profile]
    if len(cpu_profiles) != expected_cpu:
        warnings.append(f"Missing worker sampling captures: found {len(cpu_profiles)}; expected {expected_cpu}")
    if len(allocation_profiles) != expected_allocations:
        warnings.append(f"Missing worker allocation captures: found {len(allocation_profiles)}; expected {expected_allocations}")
    captures_valid = (
        len(cpu_profiles) == expected_cpu
        and len(allocation_profiles) == expected_allocations
        and all(profile["quality"]["valid"] for profile in cpu_profiles)
    )
    summary = {
        "manifest": manifest,
        "complete": len(stages) == expected and verification_path.exists() and captures_valid and not any(row["error_count"] for row in stages),
        "warnings": warnings,
        "baselines": baselines,
        "stages": stages,
        "profiles": profiles,
        "verification": json.loads(verification_path.read_text()) if verification_path.exists() else None,
        "limits": [
            "Closed-loop local workload; tested clients are not active respondent counts.",
            "Lightweight worker/GC/connection timers remain enabled in both baseline and diagnostic passes.",
            "GIL profiles include GIL-held stacks and omit GIL-releasing native work. Async profiles show running-task wall-clock samples and await ancestry; neither is labelled total CPU time.",
            "CPU mode uses non-blocking reads; GIL/wall/async modes freeze the target. Failed reads are recorded and can bias retained samples.",
            "Sampling percentages are estimates. Inclusive frame percentages overlap and must not be added together.",
            "Native markers attribute C-extension time to a Python caller; they do not resolve native symbols.",
            "Driver wall durations include scheduling/network waits and are not PostgreSQL server execution times.",
            "tracemalloc reports Python-traced retained growth/peak memory, not all temporary or native allocations.",
            "Short-run profiler-versus-control differences include normal runtime variation; they do not isolate pure profiler overhead.",
        ],
    }
    if compare:
        previous = json.loads((compare.resolve() / "summary.json").read_text())
        summary["comparison"] = comparison(summary, previous)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    with (output / "measurements.csv").open("w") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "stage",
                "phase",
                "http_requests_per_second",
                "journeys_or_operations_per_second",
                "mean_ms",
                "p50_ms",
                "p95_ms",
                "p99_ms",
                "worker_cpu_percent",
                "estimated_cpu_ms_per_request",
                "client_cpu_cores",
                "errors",
            ]
        )
        for row in stages:
            writer.writerow(
                [
                    row["task"]["id"],
                    row["task"]["phase"],
                    row["requests_per_second"],
                    row["units_per_second"],
                    *[row["request_latency"].get(key) for key in ("mean_ms", "median_ms", "p95_ms", "p99_ms")],
                    [w["cpu_percent"] for w in row["utilisation"]["workers"]],
                    row["utilisation"]["cpu_ms_per_request_estimate"],
                    row["client_cpu_cores"],
                    row["error_count"],
                ]
            )
    render_html(output, summary)
    print(f"Report: {output / 'report.html'}", flush=True)
    return summary


def render_html(output: Path, summary: dict) -> None:
    escape = html.escape
    rows = []
    diagnostic_rows = []
    for row in summary["stages"]:
        workers = ", ".join(f"{w['cpu_percent']:.0f}%" for w in row["utilisation"]["workers"])
        rows.append(
            f"<tr><td>{escape(row['task']['id'])}</td><td>{row['requests_per_second']:.0f}</td><td>{row['units_per_second']:.0f}</td>"
            f"<td>{row['request_latency'].get('median_ms', 0):.1f}</td><td>{row['request_latency'].get('p95_ms', 0):.1f}</td>"
            f"<td>{row['request_latency'].get('p99_ms', 0):.1f}</td><td>{workers}</td><td>{row['error_count']}</td></tr>"
        )
        worker_data = row["utilisation"]["workers"]

        def maximum(metric):
            return max((worker["metrics"].get(metric, {}).get("max_ms", 0) for worker in worker_data), default=0)

        def pool_mean(bind):
            entries = [worker["metrics"].get(bind + ".pool_queue_or_connect", {}) for worker in worker_data]
            return sum(entry.get("sum_ms", 0) for entry in entries) / max(1, sum(entry.get("n", 0) for entry in entries))

        memory = max((worker["peak_container_memory_bytes"] for worker in worker_data), default=0) / 2**20
        change = row.get("observed_rps_change_vs_baseline_percent")
        difference = "—" if change is None else f"{change:+.1f}%"
        diagnostic_rows.append(
            f"<tr><td>{escape(row['task']['id'])}</td><td>{maximum('gc'):.1f}</td>"
            f"<td>{maximum('event_loop_lag'):.1f}</td><td>{pool_mean('core'):.3f}</td><td>{pool_mean('response'):.3f}</td>"
            f"<td>{memory:.0f}</td><td>{difference}</td></tr>"
        )
    profile_items = []
    for profile in summary["profiles"]:
        path = profile["metadata_file"]
        if profile.get("quality", {}).get("valid"):
            label = {"cpu": "CPU-execution", "gil": "GIL-held", "wall": "wall-clock", "async": "running-task wall-clock"}.get(
                profile.get("mode", "cpu"), "stack"
            )
            profile_items.append(
                f"<li><a href='{escape(profile['flamegraph_file'])}'>{escape(Path(path).stem)}</a>: "
                f"{profile['quality']['samples']} {label} samples; <a href='{escape(path)}'>quality and top frames</a></li>"
            )
        elif "quality" in profile:
            profile_items.append(
                f"<li class='warning'>{escape(Path(path).stem)}: REJECTED — {escape('; '.join(profile['quality']['problems']))}</li>"
            )
        else:
            profile_items.append(f"<li><a href='{escape(path)}'>{escape(Path(path).stem)}</a>: Python allocation diagnostics</li>")
    warnings = "".join(f"<li>{escape(warning)}</li>" for warning in summary["warnings"])
    limits = "".join(f"<li>{escape(limit)}</li>" for limit in summary["limits"])
    compare_html = ""
    if "comparison" in summary:
        comparison_data = summary["comparison"]
        if not comparison_data["comparable_configuration"]:
            compare_html += (
                "<p class='warning'>Configuration differs: "
                + escape(", ".join(comparison_data["configuration_mismatches"]))
                + ". These are not equivalent configurations.</p>"
            )
        compare_html += "<table><tr><th>Operation</th><th>Previous baseline req/s</th><th>Current baseline req/s</th><th>Change</th></tr>"
        for name, values in comparison_data["operations"].items():
            compare_html += f"<tr><td>{escape(name)}</td><td>{values['previous_mean_rps']:.0f}</td><td>{values['current_mean_rps']:.0f}</td><td>{values['change_percent']:+.1f}%</td></tr>"
        compare_html += "</table>"
    page = f"""<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>FlowForm API performance</title><style>body{{font:16px system-ui;max-width:1200px;margin:32px auto;padding:0 16px;color:#17202a}}table{{border-collapse:collapse;width:100%}}th,td{{padding:10px;border-bottom:1px solid #ddd;text-align:right}}th:first-child,td:first-child{{text-align:left}}.warning{{color:#9a2700}}a{{color:#125db3}}li{{margin:.6em 0}}</style>
<h1>FlowForm API performance</h1><p>Revision <code>{escape(summary["manifest"]["revision"])}</code>. Run {escape(summary["manifest"]["run_id"])}.</p>
<p><strong>Status: {"complete" if summary["complete"] else "incomplete or rejected diagnostics"}.</strong></p>
<p><strong>Only baseline-before and baseline-after are capacity measurements.</strong> CPU/allocation passes are diagnostics. HTTP requests/sec and complete journeys/sec are separate columns.</p>
<ul class='warning'>{warnings}</ul><table><thead><tr><th>Stage</th><th>HTTP req/s</th><th>Operations/s</th><th>P50 ms</th><th>P95 ms</th><th>P99 ms</th><th>Worker CPU</th><th>Errors</th></tr></thead><tbody>{"".join(rows)}</tbody></table>
<h2>Utilisation and profiler/control differences</h2><p>GC and event-loop maxima are observed pauses. Driver/pool times include scheduling. Profiled rate changes include normal run variation.</p>
<table><tr><th>Stage</th><th>GC max ms</th><th>Loop lag max ms</th><th>Core pool mean ms</th><th>Response pool mean ms</th><th>Container MiB</th><th>Profiled req/s change</th></tr>{"".join(diagnostic_rows)}</table>
{compare_html}
<h2>Per-worker CPU and allocation profiles</h2><p>Each chart comes from one retained capture. Async-aware captures use collapsed stacks; other modes retain replayable binaries. Rejected captures are excluded from hotspot conclusions.</p><ul>{"".join(profile_items)}</ul>
<h2>Interpretation limits</h2><ul>{limits}</ul><p><a href='summary.json'>Full analysis and profiler/control differences</a> · <a href='measurements.csv'>CSV</a> · <a href='manifest.json'>Run configuration and image identity</a></p></html>"""
    (output / "report.html").write_text(page)
