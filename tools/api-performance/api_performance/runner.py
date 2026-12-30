"""Disposable Docker orchestration; the CLI owns its complete lifecycle."""

import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .analysis import analyse_run

LABEL = "flowform.performance.run"
REPOSITORY = Path(__file__).resolve().parents[3] / "backend"


def docker_executable(configured: str | None = None) -> str:
    executable = configured or os.environ.get("FLOWFORM_DOCKER") or shutil.which("docker")
    desktop = Path("/mnt/wsl/docker-desktop/cli-tools/usr/bin/docker")
    executable = executable or (str(desktop) if desktop.is_file() else None) or shutil.which("docker.exe")
    if executable is None:
        raise RuntimeError("Docker CLI unavailable; set FLOWFORM_DOCKER or enable Docker Desktop WSL integration")
    return executable


def docker(executable: str, *args: str, check: bool = True, timeout: int = 120):
    result = subprocess.run([executable, *args], capture_output=True, text=True, timeout=timeout)  # noqa: S603 - argument list, selected Docker executable
    if check and result.returncode:
        # Do not print full environment/command arguments: they contain local test credentials.
        raise RuntimeError(f"Docker {args[0]} failed: {result.stderr[-2500:]}")
    return result


def cleanup_run(output: Path, configured: str | None = None) -> None:
    manifest = json.loads((output / "manifest.json").read_text())
    identity = manifest["run_id"]
    if not re.fullmatch(r"[a-f0-9]{12}", identity):
        raise ValueError("Invalid run identity; refusing cleanup")
    executable = docker_executable(configured or manifest.get("docker"))
    # Select by exact run label, rather than trusting container names in a file.
    containers = docker(executable, "ps", "-aq", "--filter", f"label={LABEL}={identity}").stdout.split()
    if containers:
        docker(executable, "rm", "--force", "--volumes", *containers)
    networks = docker(executable, "network", "ls", "-q", "--filter", f"label={LABEL}={identity}").stdout.split()
    for network in networks:
        docker(executable, "network", "rm", network)
    (output / "cleanup.json").write_text(json.dumps({"complete": True, "epoch": time.time()}) + "\n")
    print(f"Cleaned resources for run {identity}", flush=True)


def initialize_databases(executable, db):
    deadline = time.monotonic() + 60
    while docker(executable, "exec", db, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode:
        if time.monotonic() > deadline:
            raise TimeoutError("Disposable PostgreSQL did not become ready")
        time.sleep(0.25)
    for database, bind in (("new_core", "core"), ("new_response", "response")):
        docker(executable, "exec", db, "createdb", "-U", "postgres", database)
        docker(executable, "exec", db, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-d", database, "-f", f"/schema/{bind}.sql")


def build_image(executable, output, image):
    with (output / "logs/build.log").open("w") as log:
        root = REPOSITORY.parent
        build = [executable, "build", "-f", str(root / "infra/containers/images/backend/Dockerfile"), "-t", image, str(root)]
        result = subprocess.run(build, stdout=log, stderr=subprocess.STDOUT)  # noqa: S603 - fixed build/load commands, no shell
    if result.returncode:
        raise RuntimeError(f"Image build failed; see {output / 'logs/build.log'}")


def measurement_phases(args):
    phases = ["baseline-before"]
    if args.profiler != "none":
        phases.extend("sampling-" + mode for mode in args.sampling_modes)
    if args.allocations:
        phases.append("allocations")
    phases.append("baseline-after")
    return phases


def run_benchmark(args) -> None:
    identity = secrets.token_hex(6)
    executable = docker_executable(args.docker)
    output = (args.output or REPOSITORY / ".artifacts" / f"api-performance-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{identity[:4]}").resolve()
    if output.exists():
        raise ValueError(f"Choose a new output directory; {output} already exists")
    output.mkdir(parents=True)
    for name in ("stages", "profiles", "logs"):
        (output / name).mkdir()
    tooling = output / "tooling"
    tooling.mkdir(parents=True)
    shutil.copytree(Path(__file__).parent, tooling / "api_performance", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    prefix = "flowform-perf-" + identity
    api, db, client, profiler, network = (prefix + suffix for suffix in ("-api", "-db", "-client", "-profiler", "-network"))
    image = "flowform-performance:" + identity
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git is required to record the benchmark revision")
    revision = subprocess.check_output([git, "rev-parse", "HEAD"], cwd=REPOSITORY, text=True).strip()  # noqa: S603 - resolved git executable
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "run_id": identity,
        "revision": revision,
        "docker": executable,
        "git_status": subprocess.check_output([git, "status", "--short"], cwd=REPOSITORY, text=True),  # noqa: S603 - resolved git executable
        "tooling_sha256": {str(path.relative_to(tooling)): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(tooling.rglob("*.py"))},
        "created_at": datetime.now(UTC).isoformat(),
        "options": {key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()},
        "method": {
            "load": "closed-loop; no think time; independent load processes",
            "warmup_seconds": 2,
            "headline": "baseline-before and baseline-after only; CPU/allocation profiles never used as capacity figures",
            "profiling": "Optional Tachyon sampling; modes remain separately labelled and calibrated",
            "providers": "local authenticated AES-GCM KMS; anonymous requests; no Auth0, WAN/TLS or real AWS latency",
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (output / "runtime.json").write_text(json.dumps({key: secrets.token_hex(32) for key in ("root", "signing", "secret")}))
    label = ["--label", f"{LABEL}={identity}"]
    mounts = ["-v", f"{tooling}:/bench:ro", "-v", f"{output}:/results"]
    environment = [
        "-e",
        "PYTHONPATH=/bench:/app",
        "-e",
        f"FLOWFORM_PERF_FIELDS={args.fields}",
        "-e",
        f"FLOWFORM_PERF_SURVEY={args.survey}",
        "-e",
        "AWS_EC2_METADATA_DISABLED=true",
        "-e",
        "DATABASE_CORE_URL=postgresql+asyncpg://postgres:benchmark@db/new_core",
        "-e",
        "DATABASE_RESPONSE_URL=postgresql+asyncpg://postgres:benchmark@db/new_response",
    ]
    app_args = ["--network", network, *label, *mounts, *environment, image]
    interrupted = signal.getsignal(signal.SIGTERM)

    def terminate(signum, frame):
        raise KeyboardInterrupt("Performance run terminated")

    signal.signal(signal.SIGTERM, terminate)
    failed_profiles = []
    background_processes = []
    try:
        print(f"Output: {output}\nBuilding the current runtime image…", flush=True)
        build_image(executable, output, image)
        manifest["image_id"] = docker(executable, "image", "inspect", image, "--format", "{{.Id}}").stdout.strip()
        manifest["docker_host"] = json.loads(docker(executable, "info", "--format", "{{json .}}").stdout)
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        docker(executable, "network", "create", "--internal", *label, network)
        if args.profiler != "none":
            print("Calibrating selected Tachyon modes against a known uvloop CPU task…", flush=True)
            calibration = docker(
                executable,
                "run",
                "--rm",
                "--cpus",
                "2",
                "--memory",
                "1g",
                "--no-healthcheck",
                "--cap-add",
                "SYS_PTRACE",
                "--security-opt",
                "seccomp=unconfined",
                *app_args,
                "python",
                "-m",
                "api_performance.profiles",
                "--self-test",
                ",".join(args.sampling_modes),
                check=False,
            )
            (output / "logs/calibration.log").write_text(calibration.stdout + calibration.stderr)
            if calibration.returncode:
                raise RuntimeError("Tachyon calibration failed; inspect logs/calibration.log. No API profiles accepted.")
        docker(
            executable,
            "run",
            "-d",
            "--name",
            db,
            "--network",
            network,
            "--network-alias",
            "db",
            *label,
            "--cpus",
            "2",
            "--memory",
            "2g",
            "-e",
            "POSTGRES_PASSWORD=benchmark",
            "-v",
            f"{REPOSITORY / 'schema'}:/schema:ro",
            args.postgres_image,
            "-c",
            "max_connections=200",
        )
        initialize_databases(executable, db)
        docker(executable, "run", "--rm", *app_args, "python", "-m", "api_performance.app")
        docker(
            executable,
            "run",
            "-d",
            "--name",
            api,
            "--network-alias",
            "api",
            "--cpus",
            str(args.cpus),
            "--memory",
            args.memory,
            *app_args,
            "uvicorn",
            "api_performance.app:create_app",
            "--factory",
            "--host",
            "0.0.0.0",  # noqa: S104 - isolated private Docker network; no published ports
            "--port",
            "5000",  # noqa: S104 - private Docker network; no published ports
            "--workers",
            str(args.workers),
            "--no-access-log",
            "--log-level",
            "warning",
        )
        probe = "import urllib.request; assert urllib.request.urlopen('http://127.0.0.1:5000/api/v1/health/ready').status==200"
        deadline = time.monotonic() + 60
        while True:
            ready = docker(executable, "exec", api, "python", "-c", probe, check=False).returncode == 0
            workers = [json.loads(path.read_text())["pid"] for path in output.glob("runtime-*.json")]
            if ready and len(workers) == args.workers:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("Expected API worker count/readiness not reached; inspect logs")
            time.sleep(0.25)
        manifest["worker_pids"] = sorted(workers)
        manifest["worker_runtime"] = [json.loads(path.read_text()) for path in sorted(output.glob("runtime-*.json"))]
        manifest["postgres"] = docker(
            executable, "exec", db, "psql", "-U", "postgres", "-Atc", "SHOW server_version; SHOW fsync; SHOW synchronous_commit"
        ).stdout.splitlines()
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for phase in measurement_phases(args):
            for operation in args.operations:
                stage = f"{phase}-{operation}"
                seconds = args.seconds if phase.startswith("baseline") else args.profile_seconds
                task = {
                    "id": stage,
                    "phase": phase,
                    "operation": operation,
                    "seconds": seconds,
                    "concurrency": args.concurrency,
                    "client_processes": args.client_processes,
                }
                (output / "task.json").write_text(json.dumps(task))
                for marker in ("load-ready", "profile-started", "window.json"):
                    (output / marker).unlink(missing_ok=True)
                print(f"{stage}: {args.concurrency} clients, {seconds}s", flush=True)
                with (output / "logs" / (stage + ".log")).open("w") as log:
                    load = subprocess.Popen(  # noqa: S603 - fixed load command, no shell
                        [
                            executable,
                            "run",
                            "--rm",
                            "--name",
                            client,
                            "--network",
                            network,
                            *label,
                            "--cpus",
                            "4",
                            "--memory",
                            "2g",
                            *mounts,
                            *environment,
                            image,
                            "python",
                            "-m",
                            "api_performance.load",
                        ],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )  # noqa: S603 - fixed build/load commands, no shell
                    background_processes.append(load)
                    deadline = time.monotonic() + 70
                    while not (output / "load-ready").exists():
                        if load.poll() is not None or time.monotonic() > deadline:
                            raise RuntimeError(f"Load setup failed/timed out; inspect logs/{stage}.log")
                        time.sleep(0.05)
                    sampler = None
                    if phase.startswith("sampling-"):
                        # The sidecar has its own CPU budget. Only it gets ptrace permissions.
                        with (output / "logs" / (stage + "-sampler.log")).open("w") as sampler_log:
                            sampler = subprocess.Popen(  # noqa: S603 - fixed profiler command, no shell
                                [
                                    executable,
                                    "run",
                                    "--rm",
                                    "--name",
                                    profiler,
                                    "--pid",
                                    f"container:{api}",
                                    "--cap-add",
                                    "SYS_PTRACE",
                                    "--security-opt",
                                    "seccomp=unconfined",
                                    "--no-healthcheck",
                                    *label,
                                    "--cpus",
                                    "1",
                                    "--memory",
                                    "1g",
                                    *mounts,
                                    *environment,
                                    image,
                                    "python",
                                    "-m",
                                    "api_performance.profiles",
                                    stage,
                                    ",".join(map(str, sorted(workers))),
                                    str(seconds + 4),
                                    str(args.sample_rate),
                                    phase.removeprefix("sampling-"),
                                ],
                                stdout=sampler_log,
                                stderr=subprocess.STDOUT,
                            )  # noqa: S603 - fixed profiler command, no shell
                            background_processes.append(sampler)
                            deadline = time.monotonic() + 20
                            while not (output / "profile-started").exists():
                                if sampler.poll() is not None or time.monotonic() > deadline:
                                    raise RuntimeError(f"Profiler startup failed; inspect logs/{stage}-sampler.log")
                                time.sleep(0.05)
                    start = time.time() + 1
                    window = {"id": stage, "phase": phase, "start_epoch": start, "end_epoch": start + seconds}
                    temporary = output / "window.tmp"
                    temporary.write_text(json.dumps(window))
                    temporary.replace(output / "window.json")
                    code = load.wait(timeout=seconds + 65)
                    if code:
                        raise RuntimeError(f"Load failed; inspect logs/{stage}.log")
                    if sampler is not None and sampler.wait(timeout=seconds + 90):
                        failed_profiles.append(stage)
                    if phase == "allocations":
                        deadline = time.monotonic() + 20
                        expected = [output / "profiles" / f"{stage}-worker-{pid}-allocations.json" for pid in workers]
                        while not all(path.exists() for path in expected):
                            if time.monotonic() > deadline:
                                raise RuntimeError(f"Not every worker saved allocations for {stage}")
                            time.sleep(0.05)
                    current_workers = [json.loads(path.read_text())["pid"] for path in output.glob("runtime-*.json")]
                    if sorted(current_workers) != sorted(workers):
                        raise RuntimeError("API worker restart detected; profiles cannot be compared with the original workers")
                recorded = json.loads((output / "stages" / (stage + ".json")).read_text())
                print(
                    f"  {recorded['requests_per_second']:.0f} HTTP requests/s; p95 {recorded['request_latency'].get('p95_ms', 0):.1f} ms; errors {recorded['error_count']}",
                    flush=True,
                )
                if recorded["error_count"]:
                    raise RuntimeError(f"HTTP errors in {stage}; results are not passing capacity")
        if {"journey", "save"}.intersection(args.operations):
            docker(executable, "exec", api, "python", "-m", "api_performance.app", "verify")
        else:
            (output / "new-verification.json").write_text(json.dumps({"persistence": "not applicable (no snapshot writes)"}))
        if failed_profiles:
            raise RuntimeError(f"Profiles failed validation: {', '.join(failed_profiles)}. Baseline results remain available.")
    finally:
        for component, name in (("api", api), ("database", db)):
            logs = docker(executable, "logs", name, check=False)
            (output / "logs" / (component + ".log")).write_text(logs.stdout + logs.stderr)
        try:
            cleanup_run(output, executable)
        finally:
            for process in background_processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=5)
            signal.signal(signal.SIGTERM, interrupted)
            for filename in ("runtime.json", "new-seed.json"):
                (output / filename).unlink(missing_ok=True)
            analyse_run(output, args.compare)
