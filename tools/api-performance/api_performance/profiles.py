"""Per-worker Tachyon CPU/wall captures; raw data is never silently repaired."""

import json
import math
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from .flamegraph import render_collapsed


def validate_collapsed(path: Path, minimum: int = 50) -> dict:
    leaves = Counter()
    inclusive = Counter()
    samples = 0
    invalid = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        try:
            stack, value = line.rsplit(" ", 1)
            count = int(value)
            frames = stack.split(";")
            if count <= 0 or not all(frames) or any(char in stack for char in ("\x00", "\ufffd")):
                raise ValueError("invalid stack/count")
        except ValueError:
            invalid.append(number)
            continue
        samples += count
        leaves[frames[-1]] += count
        for frame in set(frames):
            inclusive[frame] += count
    problems = []
    if invalid:
        problems.append(f"Malformed collapsed-stack records at lines {invalid[:10]}")
    if samples < minimum:
        problems.append(f"Only {samples} retained stack samples; minimum is {minimum}")
    suspicious = sum(count for frame, count in leaves.items() if any(marker in frame.lower() for marker in ("<invalid>", "<unknown>", "???")))
    if suspicious > samples * 0.01:
        problems.append("More than 1% of leaf samples contain unknown/invalid frames")
    return {
        "valid": not problems,
        "problems": problems,
        "samples": samples,
        "top_self_samples": [{"frame": name, "samples": count, "percent": count / max(1, samples) * 100} for name, count in leaves.most_common(30)],
        "top_inclusive_samples": [
            {"frame": name, "samples": count, "percent": count / max(1, samples) * 100} for name, count in inclusive.most_common(30)
        ],
    }


def sampler_diagnostics(log: str) -> dict:
    # Preserve the full log too. The log format is a CPython CLI detail;
    # missing counters are explicit rather than guessed from sample counts.
    clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", log)
    error = re.search(r"Error rate:\s*([0-9.]+)", clean)
    captured = re.search(r"Captured\s+([0-9,]+)\s+samples?", clean)
    return {"error_rate_percent": float(error[1]) if error else None, "reported_samples": int(captured[1].replace(",", "")) if captured else None}


def sampler_command(pid: int, stem: Path, seconds: int, rate: int, mode: str) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "profiling.sampling",
        "attach",
        "--mode",
        mode,
        "--native",
        "--realtime-stats",
        "--sampling-rate",
        str(rate),
        "--duration",
        str(seconds),
        "--binary",
        "--compression",
        "none",
        "--output",
        str(stem.with_suffix(".bin")),
        str(pid),
    ]
    if mode != "cpu":
        command.insert(-1, "--blocking")
    if mode == "async":
        index = command.index("--mode")
        del command[index : index + 2]
        for argument in ("--native", "--binary", "--compression", "none"):
            command.remove(argument)
        command.insert(-1, "--collapsed")
        command[command.index("--output") + 1] = str(stem.with_suffix(".collapsed"))
        command[-1:-1] = ["--async-aware", "--async-mode", "running"]
    return command


def capture(stage: str, pids: list[int], seconds: int, rate: int, mode: str = "cpu") -> None:
    if mode not in ("cpu", "wall", "gil", "async"):
        raise ValueError("Unsupported sampling mode")
    output = Path("/results/profiles")
    children = []
    for pid in pids:
        stem = output / f"{stage}-worker-{pid}"
        log = stem.with_suffix(".log").open("w")
        command = sampler_command(pid, stem, seconds, rate, mode)
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)  # noqa: S603 - fixed interpreter/module and numeric PIDs
        children.append((pid, stem, process, log, time.time(), command))
    Path("/results/profile-started").touch()
    failures = []
    for pid, stem, process, log, started, command in children:
        metadata: dict[str, Any] = {
            "pid": pid,
            "stage": stage,
            "command": command,
            "started_epoch": started,
            "python": sys.version,
            "blocking": mode != "cpu",
            "mode": mode,
            "async_reconstruction": mode == "async",
            "rate_hz": rate,
        }
        try:
            code = process.wait(timeout=seconds + 30)
            log.close()
            metadata.update({"returncode": code, "ended_epoch": time.time()})
            if code:
                raise RuntimeError(f"Sampler exited {code}; inspect {stem.name}.log")
            for flag, suffix in () if mode == "async" else (("--collapsed", ".collapsed"), ("--flamegraph", ".html")):
                replay = subprocess.run(  # noqa: S603 - fixed interpreter and capture replay
                    [
                        sys.executable,
                        "-m",
                        "profiling.sampling",
                        "replay",
                        flag,
                        "--output",
                        str(stem.with_suffix(suffix)),
                        str(stem.with_suffix(".bin")),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )  # noqa: S603 - fixed capture replay, no shell
                if replay.returncode:
                    raise RuntimeError(f"Cannot replay raw capture: {replay.stderr[-500:]}")
            quality = validate_collapsed(stem.with_suffix(".collapsed"), minimum=max(50, math.ceil(seconds * rate * 0.05)))
            if mode == "async" and quality["valid"]:
                render_collapsed(stem.with_suffix(".collapsed"), stem.with_suffix(".html"))
            diagnostics = sampler_diagnostics(stem.with_suffix(".log").read_text())
            quality["sampler_diagnostics"] = diagnostics
            if diagnostics["error_rate_percent"] is None:
                quality["problems"].append("Sampler did not report an error rate")
            quality["warnings"] = []
            if diagnostics["error_rate_percent"] is not None and diagnostics["error_rate_percent"] > 5:
                quality["warnings"].append(f"{diagnostics['error_rate_percent']:.2f}% failed reads; partial samples may bias attribution")
            if diagnostics["error_rate_percent"] is not None and diagnostics["error_rate_percent"] >= 50:
                quality["problems"].append("At least half of sampler reads failed; capture is too incomplete")
            quality["valid"] = not quality["problems"]
            metadata["quality"] = quality
            if not quality["valid"]:
                failures.append(f"worker {pid}: {'; '.join(quality['problems'])}")
        except Exception as error:
            metadata["quality"] = {"valid": False, "problems": [str(error)]}
            failures.append(f"worker {pid}: {error}")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            log.close()
            stem.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n")
    if failures:
        raise RuntimeError("Untrusted sampling profile: " + " | ".join(failures))


def self_test(modes: list[str]) -> None:
    """Verify both selected modes against a known CPU hotspot on this build."""
    code = (
        "import time,asyncio,uvloop\n"
        "def known_cpu_hotspot():\n"
        " value=0\n"
        " for index in range(50000): value=(value*31+index)%1000003\n"
        " return value\n"
        "async def workload():\n"
        " end=time.monotonic()+45\n"
        " while time.monotonic()<end:\n"
        "  known_cpu_hotspot()\n"
        "  await asyncio.sleep(0)\n"
        "uvloop.run(workload())\n"
    )
    outcomes = []
    for mode in modes:
        target = subprocess.Popen([sys.executable, "-c", code])  # noqa: S603 - fixed calibration program, no shell
        try:
            time.sleep(0.2)
            stage = "calibration-" + mode
            capture(stage, [target.pid], 2, 100, mode)
            metadata = json.loads(Path(f"/results/profiles/{stage}-worker-{target.pid}.json").read_text())
            frames = metadata["quality"]["top_inclusive_samples"]
            if not any("known_cpu_hotspot" in row["frame"] and row["percent"] > 50 for row in frames):
                raise RuntimeError(f"{mode}: calibration hotspot missing; refusing to profile the API")
            outcomes.append({"mode": mode, "valid": True, "samples": metadata["quality"]["samples"]})
        finally:
            target.terminate()
            target.wait(timeout=10)
    Path("/results/calibration.json").write_text(json.dumps({"valid": True, "modes": outcomes}, indent=2) + "\n")


if __name__ == "__main__":
    if sys.argv[1] == "--self-test":
        self_test(sys.argv[2].split(","))
    else:
        capture(sys.argv[1], [int(pid) for pid in sys.argv[2].split(",")], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])
