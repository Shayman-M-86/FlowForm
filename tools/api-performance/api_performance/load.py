"""Four independent clients; warmup and setup never enter measured samples."""

import asyncio
import json
import math
import multiprocessing
import queue
import time
from collections import Counter
from pathlib import Path
from statistics import mean, median

import httpx

OUTPUT = Path("/results")


def stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(values),
        "mean_ms": mean(values),
        "median_ms": median(values),
        **{f"p{p}_ms": ordered[math.ceil(len(values) * p / 100) - 1] for p in (95, 99)},
        "min_ms": ordered[0],
        "max_ms": ordered[-1],
    }


class Driver:
    def __init__(self):
        self.seed = json.loads((OUTPUT / "new-seed.json").read_text())
        self.client = httpx.AsyncClient(
            base_url="http://api:5000", timeout=30, trust_env=False, limits=httpx.Limits(max_connections=1024, max_keepalive_connections=1024)
        )

    async def request(self, method: str, path: str, body=None):
        began = time.perf_counter()
        response = await self.client.request(method, path, json=body, headers={"Cookie": ""})
        elapsed = (time.perf_counter() - began) * 1000
        if response.status_code not in (200, 201):
            # Error bodies can include credentials: persist only status and route.
            raise RuntimeError(f"HTTP {response.status_code} at {path}")
        return response, elapsed

    async def resolve(self):
        return await self.request("POST", "/respondent/links/resolve", {"invitation": self.seed["invitation"]})

    async def start(self, resolved):
        response, elapsed = await self.request("POST", "/respondent/submission-sessions", {"access_token": resolved.json()["access"]["token"]})
        return {"token": response.json()["submission_token"], "revision": 0}, elapsed

    async def save(self, session):
        session["revision"] += 1
        return await self.request(
            "PUT",
            "/respondent/submission-sessions/current/snapshot",
            {
                "submission_token": session["token"],
                "revision": str(session["revision"]),
                "answers": self.seed["answers"],
            },
        )

    async def operation(self, name: str, prepared):
        if name in ("http", "select1", "lookup", "insert"):
            path = "/health/live" if name == "http" else "/__diag/" + name
            _, elapsed = await self.request("GET", path)
            return [(name, elapsed)]
        if name == "resolve":
            _, elapsed = await self.resolve()
            return [(name, elapsed)]
        if name == "start":
            _, elapsed = await self.start(prepared)
            return [(name, elapsed)]
        if name == "save":
            _, elapsed = await self.save(prepared)
            return [(name, elapsed)]
        resolved, resolve_ms = await self.resolve()
        session, start_ms = await self.start(resolved)
        _, save_ms = await self.save(session)
        return [("resolve", resolve_ms), ("start", start_ms), ("save", save_ms)]


async def client_shard(task: dict, clients: int, ready, gate, results) -> None:
    driver = Driver()
    prepared = []
    try:
        for _ in range(clients):
            state = None
            if task["operation"] in ("start", "save"):
                state, _ = await driver.resolve()
                if task["operation"] == "save":
                    state, _ = await driver.start(state)
                    await driver.save(state)
            prepared.append(state)
        recording = False
        stop = False
        samples, units, lag = [], [], []
        endpoints = {}
        errors = Counter()

        async def worker(index):
            while not stop:
                measured = recording
                began = time.perf_counter()
                try:
                    timings = await driver.operation(task["operation"], prepared[index])
                    if measured:
                        units.append((time.perf_counter() - began) * 1000)
                        samples.extend(value for _, value in timings)
                        for name, value in timings:
                            endpoints.setdefault(name, []).append(value)
                except Exception as error:
                    if not measured:
                        raise  # Invalid setup/warmup must fail, rather than disappear.
                    errors[f"{type(error).__name__}: {error}"] += 1

        async def observer():
            while not stop:
                began = time.perf_counter()
                await asyncio.sleep(0.02)
                if recording:
                    lag.append(max(0, (time.perf_counter() - began - 0.02) * 1000))

        workers = [asyncio.create_task(worker(index)) for index in range(clients)]
        observer_task = asyncio.create_task(observer())
        await asyncio.sleep(2)
        for worker_task in workers:
            if worker_task.done():
                worker_task.result()
        ready.put(True)
        deadline = time.monotonic() + 60
        while not gate.is_set():
            if time.monotonic() > deadline:
                raise TimeoutError("Controller did not release the load stage")
            await asyncio.sleep(0.02)
        window = json.loads((OUTPUT / "window.json").read_text())
        await asyncio.sleep(max(0, window["start_epoch"] - time.time()))
        began = time.perf_counter()
        cpu_began = time.process_time()
        recording = True
        await asyncio.sleep(task["seconds"])
        recording = False
        stop = True
        await asyncio.gather(*workers, observer_task)
        elapsed = time.perf_counter() - began
        results.put(
            {
                "samples": samples,
                "units": units,
                "endpoints": endpoints,
                "lag": lag,
                "errors": dict(errors),
                "seconds_including_drain": elapsed,
                "cpu_seconds": time.process_time() - cpu_began,
            }
        )
    finally:
        await driver.client.aclose()


def child(task, clients, ready, gate, results):
    try:
        asyncio.run(client_shard(task, clients, ready, gate, results))
    except BaseException as error:
        ready.put({"fatal": repr(error)})
        results.put({"fatal": repr(error)})


def main() -> None:
    task = json.loads((OUTPUT / "task.json").read_text())
    count = min(task["client_processes"], task["concurrency"])
    context = multiprocessing.get_context("spawn")
    ready, results, gate = context.Queue(), context.Queue(), context.Event()
    processes = []
    try:
        for index in range(count):
            clients = task["concurrency"] // count + int(index < task["concurrency"] % count)
            process = context.Process(target=child, args=(task, clients, ready, gate, results))
            process.start()
            processes.append(process)
        for _ in processes:
            status = ready.get(timeout=60)
            if isinstance(status, dict):
                raise RuntimeError(status["fatal"])
        (OUTPUT / "load-ready").touch()
        deadline = time.monotonic() + 60
        while not (OUTPUT / "window.json").exists():
            if time.monotonic() > deadline:
                raise TimeoutError("Missing measurement window")
            time.sleep(0.02)
        gate.set()
        shards = []
        for _ in processes:
            row = results.get(timeout=task["seconds"] + 60)
            if "fatal" in row:
                raise RuntimeError(row["fatal"])
            shards.append(row)
        wall = max(row["seconds_including_drain"] for row in shards)
        samples = [value for row in shards for value in row["samples"]]
        units = [value for row in shards for value in row["units"]]
        errors = Counter()
        endpoints = {}
        for row in shards:
            errors.update(row["errors"])
            for name, values in row["endpoints"].items():
                endpoints.setdefault(name, []).extend(values)
        result = {
            "task": task,
            "window": json.loads((OUTPUT / "window.json").read_text()),
            "seconds_including_drain": wall,
            "requests_per_second": len(samples) / wall,
            "units_per_second": len(units) / wall,
            "request_latency": stats(samples),
            "unit_latency": stats(units),
            "endpoints": {name: stats(v) for name, v in endpoints.items()},
            "errors": dict(errors),
            "error_count": sum(errors.values()),
            "client_cpu_cores": sum(row["cpu_seconds"] for row in shards) / wall,
            "client_loop_lag": stats([value for row in shards for value in row["lag"]]),
            "raw_request_ms": samples,
            "raw_unit_ms": units,
            "raw_endpoints": endpoints,
        }
        (OUTPUT / "stages" / (task["id"] + ".json")).write_text(json.dumps(result, indent=2) + "\n")
    except queue.Empty as error:
        raise TimeoutError("A load shard did not report completion") from error
    finally:
        for process in processes:
            process.join(timeout=2)
            if process.is_alive():
                process.terminate()
                process.join(timeout=2)


if __name__ == "__main__":
    main()
