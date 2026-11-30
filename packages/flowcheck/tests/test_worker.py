"""Exercise the real stdio worker across edits, failures and retirement."""

import json
import select
import subprocess
import sys

import pytest

pytest.importorskip("flowcheck")

from flowcheck.cli import report  # noqa: E402
from test_flowcheck import app_copy as app_copy  # noqa: E402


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


def test_worker_rebuilds_edits_creations_deletions_and_restorations(app_copy, worker):
    process = worker()
    first = request(process, {"id": 1})
    result, code = expected(app_copy)
    assert first["report"] == result and first["exit_code"] == code
    errors = app_copy / "app/api/errors.py"
    original = errors.read_text()
    errors.write_text(original.replace("if status < HTTP_500_INTERNAL_SERVER_ERROR:", "if status < HTTP_503_SERVICE_UNAVAILABLE:"))
    changed = request(process, {"id": 2})
    assert changed["report"] == expected(app_copy)[0]
    assert any(row["rule"] == "FF-R5-008" for row in changed["report"]["diagnostics"])
    errors.write_text(original)
    extra = app_copy / "app/capabilities/worker_extra.py"
    extra.write_text("def unused(): return 42\n")
    created = request(process, {"id": 3})
    assert created["report"] == expected(app_copy)[0]
    assert any(row["path"].endswith("worker_extra.py") for row in created["report"]["diagnostics"])
    extra.unlink()
    restored = request(process, {"id": 4, "timings": True})
    assert "timings" in restored["report"]
    restored["report"].pop("timings")
    assert restored["report"] == first["report"]
    assert process.poll() is None


def test_worker_recovers_from_bad_requests_and_analysis_errors(app_copy, worker):
    process = worker()
    invalid = request(process, "not json")
    assert invalid["exit_code"] == 2 and "error" in invalid["report"]
    source = app_copy / "app/capabilities/broken.py"
    source.write_text("def broken(:\n")
    invalid = request(process, {"id": 2})
    assert invalid["exit_code"] == 2 and "broken.py" in invalid["report"]["error"]
    source.unlink()
    valid = request(process, {"id": 3})
    assert valid["report"] == expected(app_copy)[0]


def test_worker_retires_at_request_limit(worker):
    process = worker("--max-requests", "2")
    assert request(process, {"id": 1})["recycle"] is False
    assert request(process, {"id": 2})["recycle"] is True
    assert process.wait(timeout=10) == 0


def test_idle_worker_exits_without_an_analysis(worker):
    process = worker("--idle-timeout", "0.1")
    assert process.wait(timeout=5) == 0


def test_configuration_change_restarts_worker_before_analysis(app_copy, worker):
    process = worker()
    request(process, {"id": 1})
    (app_copy / "pyproject.toml").write_text("# changed environment\n")
    assert request(process, {"id": 2}) == {"protocol_version": 1, "id": 2, "restart": True}
    assert process.wait(timeout=10) == 0
