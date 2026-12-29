"""Benchmark-only utilisation and connection-wait instrumentation."""

import asyncio
import gc
import json
import os
import sys
import sysconfig
import time
import tracemalloc
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin
from litestar import get
from sqlalchemy import insert, select, text

from app.models.orm import Project, Survey

RESULTS = Path("/results")
TAG = "run"
METRICS = defaultdict(list)
COUNTS = Counter()
PEAKS = Counter()
POOL_ACTIVE = Counter()


def record(name, started):
    METRICS[name].append((time.perf_counter() - started) * 1000)


def values(samples):
    if not samples:
        return {"n": 0, "sum_ms": 0}
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "sum_ms": sum(ordered),
        "mean_ms": sum(ordered) / len(ordered),
        "p50_ms": ordered[len(ordered) // 2],
        "p95_ms": ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))],
        "p99_ms": ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))],
        "max_ms": ordered[-1],
    }


def cgroup():
    result = {}
    base = Path("/sys/fs/cgroup")
    for name in ("cpu.stat", "cpu.max", "cpu.pressure", "cpuset.cpus.effective", "memory.current", "memory.events", "io.pressure"):
        try:
            result[name] = (base / name).read_text().strip()
        except OSError:
            pass
    return result


def patch_pool(name, engine):
    pool = engine.sync_engine.pool
    original_get = pool._do_get
    original_return = pool._do_return_conn

    def get_connection():
        began = time.perf_counter()
        try:
            connection = original_get()
            connection.info["_utilisation_checkout"] = time.perf_counter()
            POOL_ACTIVE[name] += 1
            PEAKS[name] = max(PEAKS[name], POOL_ACTIVE[name])
            return connection
        finally:
            record(name + ".pool_queue_or_connect", began)

    def return_connection(connection):
        started = connection.info.pop("_utilisation_checkout", None)
        if started is not None:
            record(name + ".connection_held", started)
            POOL_ACTIVE[name] -= 1
        return original_return(connection)

    pool._do_get = get_connection
    pool._do_return_conn = return_connection
    dialect = engine.sync_engine.dialect
    for method, label in (
        ("do_ping", "ping"),
        ("do_execute", "sql_execute"),
        ("do_executemany", "sql_executemany"),
        ("do_commit", "commit"),
        ("do_rollback", "rollback"),
    ):
        original = getattr(dialect, method)

        def timed(*args, _original=original, _label=label, **kwargs):
            began = time.perf_counter()
            try:
                return _original(*args, **kwargs)
            finally:
                record(name + "." + _label, began)

        setattr(dialect, method, timed)


class Observed:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        began = time.perf_counter()
        name = scope["path"]
        COUNTS["started:" + name] += 1
        try:
            return await self.app(scope, receive, send)
        finally:
            COUNTS["finished:" + name] += 1
            record("http:" + name, began)


@asynccontextmanager
async def monitor(app):
    pid = os.getpid()
    plugins = app.plugins.get(SQLAlchemyPlugin)
    engines = {name: config.get_engine() for name, config in zip(("core", "response"), plugins.config, strict=True)}
    pools = {
        name: {
            "class": type(engine.sync_engine.pool).__name__,
            "size": engine.sync_engine.pool.size(),
            "max_overflow": engine.sync_engine.pool._max_overflow,
            "pre_ping": engine.sync_engine.pool._pre_ping,
        }
        for name, engine in engines.items()
    }
    runtime = {
        "pid": pid,
        "parent": os.getppid(),
        "python": sys.version,
        "gil": sys._is_gil_enabled(),
        "event_loop": type(asyncio.get_running_loop()).__module__ + "." + type(asyncio.get_running_loop()).__name__,
        "affinity": sorted(os.sched_getaffinity(0)),
        "pools": pools,
        "cgroup": cgroup(),
        "gc_enabled": gc.isenabled(),
        "gc_thresholds": gc.get_threshold(),
        "build": sysconfig.get_config_var("CONFIG_ARGS"),
    }
    (RESULTS / f"runtime-{pid}.json").write_text(json.dumps(runtime, indent=2))
    for name, engine in engines.items():
        patch_pool(name, engine)
    gc_start: list[float | None] = [None]

    def on_gc(phase, info):
        if phase == "start":
            COUNTS["gc_generation:" + str(info["generation"])] += 1
            gc_start[0] = time.perf_counter()
        elif gc_start[0] is not None:
            record("gc", gc_start[0])
            gc_start[0] = None

    gc.callbacks.append(on_gc)
    stopping = False

    async def observe():
        last_dump = time.monotonic()
        with (RESULTS / f"worker-{pid}.jsonl").open("a", buffering=1) as output:
            while not stopping:
                allocation_window(pid)
                began = time.perf_counter()
                await asyncio.sleep(0.01)
                METRICS["event_loop_lag"].append(max(0, (time.perf_counter() - began - 0.01) * 1000))
                if time.monotonic() - last_dump < 1:
                    continue
                row: dict[str, Any] = {
                    "epoch": time.time(),
                    "monotonic": time.monotonic(),
                    "pid": pid,
                    "process_cpu_seconds": time.process_time(),
                    "cgroup": cgroup(),
                    "counts": dict(COUNTS),
                    "peaks": dict(PEAKS),
                    "pool_active": dict(POOL_ACTIVE),
                    "gc_counts": gc.get_count(),
                    "gc_stats": gc.get_stats(),
                    "metrics": {name: values(samples) for name, samples in METRICS.items()},
                }
                try:
                    row["schedstat"] = Path("/proc/self/schedstat").read_text().strip()
                    row["threads"] = next(x for x in Path("/proc/self/status").read_text().splitlines() if x.startswith("Threads:"))
                except OSError:
                    pass
                output.write(json.dumps(row) + "\n")
                METRICS.clear()
                COUNTS.clear()
                PEAKS.clear()
                last_dump = time.monotonic()

    task = asyncio.create_task(observe())
    try:
        yield
    finally:
        stopping = True
        await task
        gc.callbacks.remove(on_gc)


ALLOCATION_STATE: dict[str, tracemalloc.Snapshot | None] = {}


def allocation_window(pid):
    path = RESULTS / "window.json"
    if not path.exists():
        return
    window = json.loads(path.read_text())
    if window["phase"] != "allocations":
        return
    identity = window["id"]
    if identity not in ALLOCATION_STATE and time.time() >= window["start_epoch"] - 0.5:
        tracemalloc.start(10)
        ALLOCATION_STATE[identity] = tracemalloc.take_snapshot()
    if identity not in ALLOCATION_STATE or ALLOCATION_STATE[identity] is None or time.time() < window["end_epoch"]:
        return
    before = ALLOCATION_STATE[identity]
    if before is None:
        return
    after = tracemalloc.take_snapshot()
    current, peak = tracemalloc.get_traced_memory()
    collected = gc.collect()
    after_gc = tracemalloc.take_snapshot()
    growth = after.compare_to(before, "traceback")
    result = {
        "pid": pid,
        "stage": identity,
        "kind": "tracemalloc Python allocations; native allocation bytes excluded",
        "current_traced_bytes": current,
        "peak_traced_bytes": peak,
        "bytes_after_explicit_gc": tracemalloc.get_traced_memory()[0],
        "objects_collected": collected,
        "top_retained_growth": [{"bytes": item.size_diff, "count": item.count_diff, "traceback": item.traceback.format()} for item in growth[:25]],
        "net_growth_after_gc_bytes": sum(item.size_diff for item in after_gc.compare_to(before, "traceback")),
    }
    (RESULTS / "profiles" / f"{identity}-worker-{pid}-allocations.json").write_text(json.dumps(result, indent=2) + "\n")
    tracemalloc.stop()
    ALLOCATION_STATE[identity] = None


def instrument(app):
    engine = app.plugins.get(SQLAlchemyPlugin).config[0].get_engine()

    @get("/__diag/select1", opt={"exclude_from_auth": True})
    async def select1() -> dict:
        async with engine.connect() as connection:
            result = await connection.scalar(text("SELECT 1"))
        return {"value": result}

    @get("/__diag/lookup", opt={"exclude_from_auth": True})
    async def lookup() -> dict:
        async with engine.connect() as connection:
            row = (await connection.execute(select(Survey.id, Survey.title).where(Survey.id == 1))).one()
        return {"id": row.id, "title": row.title}

    @get("/__diag/insert", opt={"exclude_from_auth": True})
    async def insert_row() -> dict:
        async with engine.begin() as connection:
            identity = await connection.scalar(insert(Project).values(name="performance", slug=os.urandom(16).hex()).returning(Project.id))
        return {"id": identity}

    for handler in (select1, lookup, insert_row):
        app.register(handler)
    app._lifespan_managers.append(monitor)
    return Observed(app)
