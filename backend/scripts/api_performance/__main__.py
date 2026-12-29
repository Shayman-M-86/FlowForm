"""Run with ``uv run python -m scripts.api_performance --help``."""

import argparse
from pathlib import Path

from .analysis import analyse_run
from .runner import cleanup_run, run_benchmark


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(description="Disposable Docker API benchmarks with separate, validated CPU profiles.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="build the current API, benchmark, profile each worker, analyse, and clean up")
    run.add_argument("--output", type=Path, help="new output directory; default .artifacts/api-performance-<UTC timestamp>")
    run.add_argument("--seconds", type=positive, default=15, help="measured seconds per baseline stage")
    run.add_argument("--profile-seconds", type=positive, default=15)
    run.add_argument("--concurrency", type=positive, default=48)
    run.add_argument("--workers", type=positive, default=2)
    run.add_argument("--client-processes", type=positive, default=4)
    run.add_argument("--fields", type=positive, default=50)
    run.add_argument("--cpus", type=positive, default=2)
    run.add_argument("--memory", default="1g", help="API container memory limit")
    run.add_argument(
        "--operations", default="resolve,start,save,journey", help="comma-separated: http,select1,lookup,insert,resolve,start,save,journey"
    )
    run.add_argument("--profiler", choices=("sampling", "none"), default="sampling", help="default: Tachyon frozen GIL and running-task profiles")
    run.add_argument(
        "--sampling-modes",
        default="gil,async",
        help="comma-separated Tachyon modes: gil,async,wall,cpu; CPU is non-blocking, others use frozen snapshots",
    )
    run.add_argument("--sample-rate", type=positive, default=100, help="stack samples per second per API worker")
    run.add_argument("--allocations", action="store_true", help="separate tracemalloc pass; Python allocations only, with substantial overhead")
    run.add_argument("--postgres-image", default="postgres:17")
    run.add_argument("--docker", help="Docker executable; otherwise FLOWFORM_DOCKER or auto-detect")
    run.add_argument("--compare", type=Path, help="previous output directory to compare after the run")
    analyse = commands.add_parser("analyse", help="regenerate reports from existing files without running Docker")
    analyse.add_argument("output", type=Path)
    analyse.add_argument("--compare", type=Path)
    cleanup = commands.add_parser("cleanup", help="remove only this run's labelled containers/network after an interruption")
    cleanup.add_argument("output", type=Path)
    cleanup.add_argument("--docker")
    args = parser.parse_args()
    if args.command == "analyse":
        analyse_run(args.output.resolve(), args.compare)
    elif args.command == "cleanup":
        cleanup_run(args.output.resolve(), args.docker)
    else:
        allowed = {"http", "select1", "lookup", "insert", "resolve", "start", "save", "journey"}
        args.operations = args.operations.split(",")
        if not args.operations or any(operation not in allowed for operation in args.operations):
            parser.error("--operations contains an unknown operation")
        if len(args.operations) != len(set(args.operations)):
            parser.error("--operations must not contain duplicates")
        args.sampling_modes = args.sampling_modes.split(",")
        if not args.sampling_modes or any(mode not in {"gil", "async", "wall", "cpu"} for mode in args.sampling_modes):
            parser.error("--sampling-modes contains an unknown mode")
        if len(set(args.sampling_modes)) != len(args.sampling_modes):
            parser.error("--sampling-modes must not contain duplicates")
        if args.sample_rate > 1000:
            parser.error("blocking snapshots require --sample-rate <= 1000 Hz")
        run_benchmark(args)


if __name__ == "__main__":
    main()
