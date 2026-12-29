"""Opt-in wall-clock measurements, shared with concurrent provider workers."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from threading import Lock
from time import perf_counter


@dataclass
class Measurement:
    calls: int = 0
    total_seconds: float = 0.0
    max_seconds: float = 0.0


class Timings:
    def __init__(self):
        self.total_seconds = 0.0
        self._measurements: dict[tuple[str, str, str], Measurement] = {}
        self._lock = Lock()

    def record(self, snapshot: str, category: str, name: str, elapsed: float) -> None:
        with self._lock:
            item = self._measurements.setdefault((snapshot, category, name), Measurement())
            item.calls += 1
            item.total_seconds += elapsed
            item.max_seconds = max(item.max_seconds, elapsed)

    def to_dict(self) -> dict:
        with self._lock:
            rows = [
                {
                    "snapshot": snapshot,
                    "category": category,
                    "name": name,
                    "calls": item.calls,
                    "total_seconds": item.total_seconds,
                    "max_seconds": item.max_seconds,
                }
                for (snapshot, category, name), item in self._measurements.items()
            ]
        rows.sort(key=lambda row: (-row["total_seconds"], row["snapshot"], row["category"], row["name"]))
        return {"total_seconds": self.total_seconds, "measurements": rows}


_active: ContextVar[Timings | None] = ContextVar("flowcheck_timings", default=None)
_snapshot: ContextVar[str] = ContextVar("flowcheck_timing_snapshot", default="current")


@contextmanager
def collect(enabled: bool) -> Generator[Timings | None]:
    timings = Timings() if enabled else None
    token = _active.set(timings)
    started = perf_counter() if timings is not None else 0.0
    try:
        yield timings
    finally:
        if timings is not None:
            timings.total_seconds = perf_counter() - started
        _active.reset(token)


@contextmanager
def snapshot(name: str) -> Generator[None]:
    token = _snapshot.set(name)
    try:
        yield
    finally:
        _snapshot.reset(token)


@contextmanager
def measure(name: str, category: str = "stage") -> Generator[None]:
    timings = _active.get()
    if timings is None:
        yield
        return
    label = _snapshot.get()
    started = perf_counter()
    try:
        yield
    finally:
        timings.record(label, category, name, perf_counter() - started)


def timed(name: str):
    def decorate[**P, R](function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def measured(*args: P.args, **kwargs: P.kwargs) -> R:
            if _active.get() is None:
                return function(*args, **kwargs)
            with measure(name):
                return function(*args, **kwargs)

        return measured

    return decorate
