"""Separate-process HTTP load for small snapshot speedup experiments.

The opt-in latency harness supplies the server and fixture data on stdin.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

import httpx


def server_cpu(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


async def load(config: dict) -> dict:
    results = {}
    duration = float(os.environ.get("FLOWFORM_LATENCY_LOAD_SECONDS", "8"))
    levels = [int(value) for value in os.environ.get("FLOWFORM_LATENCY_LOAD_LEVELS", "24").split(",")]
    assert 1 <= duration <= 60 and all(1 <= level <= 128 for level in levels)
    for concurrency in levels:
        async with httpx.AsyncClient(
            base_url=config["origin"],
            timeout=30,
            trust_env=False,
            limits=httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency),
        ) as client:
            tokens = []
            for _ in range(concurrency):
                response = await client.post(
                    "/respondent/submission-sessions", json={"access": {"type": "public_slug", "public_slug": config["slug"]}}
                )
                assert response.status_code == 201, f"start HTTP {response.status_code}"
                tokens.append(response.json()["submission_token"])
            errors: list[int] = []

            async def save(worker: int, revision: int) -> float:
                began = perf_counter()
                response = await client.put(
                    "/respondent/submission-sessions/current/snapshot",
                    json={"submission_token": tokens[worker], "revision": str(revision), "answers": config["answers"]},
                )
                elapsed = (perf_counter() - began) * 1000
                if response.status_code != 200:
                    errors.append(response.status_code)
                return elapsed

            for revision in (1, 2, 3):
                await asyncio.gather(*(save(worker, revision) for worker in range(concurrency)))
            assert not errors, errors
            began_cpu = server_cpu(config["server_pid"])
            began = perf_counter()
            deadline = began + duration

            async def work(worker: int) -> list[float]:
                samples = []
                revision = 4
                while perf_counter() < deadline:
                    samples.append(await save(worker, revision))
                    revision += 1
                return samples

            batches = await asyncio.gather(*(work(worker) for worker in range(concurrency)))
            wall = perf_counter() - began
            cpu = server_cpu(config["server_pid"]) - began_cpu
            assert not errors, errors
            samples = sorted(sample for batch in batches for sample in batch)
            results[str(concurrency)] = {
                "save": {
                    "concurrency": concurrency,
                    "n": len(samples),
                    "duration_seconds": wall,
                    "p50_ms": median(samples),
                    "p95_ms": samples[(len(samples) * 95 + 99) // 100 - 1],
                    "max_ms": max(samples),
                    "requests_per_second": len(samples) / wall,
                    "api_cpu_ms_per_request": cpu * 1000 / len(samples),
                    "api_cpu_percent_one_core": cpu / wall * 100,
                    "new_physical_connections": {},
                    "errors": errors,
                }
            }
    return {"levels": results}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(load(json.load(sys.stdin)))))
