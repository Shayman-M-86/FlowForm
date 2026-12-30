"""Run with ``just profile-api --help``."""

import argparse
from pathlib import Path

from .analysis import analyse_run
from .latency import PARENTS, run_latency
from .runner import cleanup_run, run_benchmark


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(description="Disposable Docker API benchmarks with separate, validated CPU profiles.")
    commands = parser.add_subparsers(dest="command", required=True)
    latency = commands.add_parser("latency", help="sequential endpoint timings with optional SQL and cProfile diagnostics")
    run = commands.add_parser("load", aliases=["run", "throughput"], help="concurrent throughput and request latency")
    load_ops = ("http", "select1", "lookup", "insert", "resolve", "start", "save", "journey")
    for mode, operations, default in ((latency, PARENTS, ",".join(PARENTS)), (run, load_ops, "resolve,start,save,journey")):
        mode.add_argument("--operations", default=default, help="comma-separated operations: " + ", ".join(operations))
        mode.add_argument("--fields", type=positive, default=50)
        mode.add_argument("--survey", choices=("mixed", "text"), default="mixed" if mode is latency else "text")
        mode.add_argument("--postgres-image", default="postgres:17")
        mode.add_argument("--docker", help="Docker executable; otherwise FLOWFORM_DOCKER or auto-detect")
        mode.add_argument("--output", type=Path, help="new directory for results (default under backend/.artifacts)")
    latency.add_argument("--samples", type=positive, default=20)
    latency.add_argument("--warmup", type=int, default=3)
    latency.add_argument("--no-permission-cache", action="store_true")
    latency.add_argument("--sql", action="store_true", help="capture SQL in a separate replay")
    latency.add_argument("--profile", action="store_true", help="replay with cProfile after timing")
    run.add_argument("--profile", dest="profiler", action="store_const", const="sampling", default="none", help="add Tachyon sampling passes")
    run.add_argument("--seconds", type=positive, default=15, help="measured seconds per baseline stage")
    run.add_argument("--profile-seconds", type=positive, default=15)
    run.add_argument("--concurrency", type=positive, default=48)
    run.add_argument("--workers", type=positive, default=2)
    run.add_argument("--client-processes", type=positive, default=4)
    run.add_argument("--cpus", type=positive, default=2)
    run.add_argument("--memory", default="1g", help="API container memory limit")
    run.add_argument(
        "--sampling-modes",
        default=None,
        help="comma-separated Tachyon modes: gil,async,wall,cpu; CPU is non-blocking, others use frozen snapshots",
    )
    run.add_argument("--sample-rate", type=positive, default=100, help="stack samples per second per API worker")
    run.add_argument("--allocations", action="store_true", help="separate tracemalloc pass; Python allocations only, with substantial overhead")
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
        allowed = PARENTS if args.command == "latency" else load_ops
        args.operations = args.operations.split(",")
        if not args.operations or any(operation not in allowed for operation in args.operations):
            parser.error("--operations contains an unknown operation")
        if len(args.operations) != len(set(args.operations)):
            parser.error("--operations must not contain duplicates")
        if args.command == "latency":
            if args.warmup < 0:
                parser.error("--warmup must be nonnegative")
            run_latency(args)
            return
        if args.sampling_modes and args.profiler == "none":
            parser.error("--sampling-modes requires --profile")
        args.sampling_modes = (args.sampling_modes or "gil,async").split(",")
        if not args.sampling_modes or any(mode not in {"gil", "async", "wall", "cpu"} for mode in args.sampling_modes):
            parser.error("--sampling-modes contains an unknown mode")
        if len(set(args.sampling_modes)) != len(args.sampling_modes):
            parser.error("--sampling-modes must not contain duplicates")
        if args.sample_rate > 1000:
            parser.error("blocking snapshots require --sample-rate <= 1000 Hz")
        run_benchmark(args)


if __name__ == "__main__":
    main()
