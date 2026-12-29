"""Exercise the real stdio worker across edits, failures and retirement."""

import json
import select
import subprocess
import sys
from io import StringIO
from queue import Empty

import pytest

pytest.importorskip("flowcheck")

from flowcheck import worker as protocol  # noqa: E402
from flowcheck.cli import report  # noqa: E402
from support import app_copy as app_copy  # noqa: E402


@pytest.fixture
def worker(app_copy):
    processes = []

    def start(*options):
        process = subprocess.Popen(
            [sys.executable, "-m", "flowcheck.worker", "--root", str(app_copy), *options],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        processes.append(process)
        return process

    yield start
    for process in processes:
        if process.stdin:
            process.stdin.close()
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=10)
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()


def request(process, value):
    assert process.stdin and process.stdout
    process.stdin.write((json.dumps(value) if isinstance(value, dict) else value) + "\n")
    process.stdin.flush()
    ready, _, _ = select.select([process.stdout], [], [], 20)
    assert ready, "worker did not respond within 20 seconds"
    line = process.stdout.readline()
    assert line, "worker exited before responding"
    return json.loads(line)


def expected(root):
    result, code = report(root, "check", "HEAD", [])
    return json.loads(json.dumps(result)), code


@pytest.mark.inferred_types
def test_worker_rebuilds_edits_creations_deletions_and_restorations(app_copy, worker):
    process = worker()
    first = request(process, {"id": 1})
    result, code = expected(app_copy)
    assert first["report"] == result and first["exit_code"] == code
    # An edit to an existing file: a routes module gains a non-route function (FF-R3-009).
    routes = app_copy / "app/features/surveys/routes.py"
    original = routes.read_text()
    routes.write_text(original + "\n\ndef format_title(value: str) -> str:\n    return value.title()\n")
    changed = request(process, {"id": 2})
    assert any(row["rule"] == "FF-R3-009" for row in changed["report"]["diagnostics"])
    routes.write_text(original)
    extra = app_copy / "app/capabilities/worker_extra.py"
    extra.write_text("def unused(): return 42\n")
    created = request(process, {"id": 3})
    assert any(row["path"].endswith("worker_extra.py") for row in created["report"]["diagnostics"])
    extra.unlink()
    restored = request(process, {"id": 4, "timings": True})
    assert "timings" in restored["report"]
    restored["report"].pop("timings")
    assert restored["report"] == first["report"]
    assert process.poll() is None


def serve(root, requests, monkeypatch, analyse, **limits):
    """Test protocol/lifecycle with an explicit analyser boundary."""
    incoming = StringIO("".join((json.dumps(item) if isinstance(item, dict) else item) + "\n" for item in requests))
    outgoing = StringIO()
    monkeypatch.setattr(protocol.sys, "stdin", incoming)
    monkeypatch.setattr(protocol.sys, "stdout", outgoing)
    monkeypatch.setattr(protocol, "report", analyse)
    protocol.serve(root, [], **limits)
    return [json.loads(line) for line in outgoing.getvalue().splitlines()]


def test_worker_recovers_from_bad_requests_and_analysis_errors(tmp_path, monkeypatch):
    calls = []

    def analyse(*args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 1:
            raise ValueError("broken.py: invalid syntax")
        return {"schema_version": 1, "diagnostics": []}, 0

    invalid, failed, valid = serve(tmp_path, ["not json", {"id": 2}, {"id": 3}], monkeypatch, analyse)
    assert invalid["id"] is None and invalid["exit_code"] == 2
    assert failed["id"] == 2 and failed["exit_code"] == 2 and "broken.py" in failed["report"]["error"]
    assert valid["id"] == 3 and valid["exit_code"] == 0
    assert len(calls) == 2  # malformed requests never invoke analysis


def test_worker_retires_at_request_limit(tmp_path, monkeypatch):
    calls = []

    def analyse(*args, **kwargs):
        calls.append(args)
        return {}, 0

    first, second = serve(tmp_path, [{"id": 1}, {"id": 2}], monkeypatch, analyse, max_requests=2)
    assert first["recycle"] is False and second["recycle"] is True
    assert len(calls) == 2


def test_idle_worker_exits_without_an_analysis(tmp_path, monkeypatch):
    class IdleQueue:
        def __init__(self, **kwargs):
            pass

        def put(self, line):
            pass

        def get(self, timeout):
            assert timeout == 0.1
            raise Empty

    monkeypatch.setattr(protocol, "Queue", IdleQueue)

    def unexpected(*args, **kwargs):
        pytest.fail("an idle worker must not analyse")

    assert serve(tmp_path, [], monkeypatch, unexpected, idle_timeout=0.1) == []


def test_configuration_change_restarts_worker_before_analysis(tmp_path, monkeypatch):
    calls = []

    def analyse(*args, **kwargs):
        calls.append(args)
        (tmp_path / "pyproject.toml").write_text("# changed environment\n")
        return {}, 0

    first, second = serve(tmp_path, [{"id": 1}, {"id": 2}], monkeypatch, analyse)
    assert first["exit_code"] == 0
    assert second == {"protocol_version": 1, "id": 2, "restart": True}
    assert len(calls) == 1
