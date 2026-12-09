"""Shared pieces of the opt-in latency benchmark (``test_api_latency.py``): a
disposable Docker PostgreSQL, local KMS wrapping, a real HTTP server, and a
generated survey document with matching answers."""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Generator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_bytes, token_hex
from uuid import UUID, uuid4

import pytest
import uvicorn
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.integrations.kms import KMS


def docker_command() -> str:
    configured = os.environ.get("FLOWFORM_DOCKER")
    executable = configured or shutil.which("docker") or shutil.which("docker.exe")
    if executable is None:
        desktop = Path("/mnt/wsl/docker-desktop/cli-tools/usr/bin/docker")
        executable = str(desktop) if desktop.is_file() else None
    if executable is None:
        pytest.fail("Docker CLI unavailable; enable Docker Desktop WSL integration or set FLOWFORM_DOCKER to its executable")
    return executable


@dataclass
class Postgres:
    executable: str
    container: str
    password: str = field(repr=False)
    port: int
    image: str
    version: str
    image_id: str

    def url(self, database: str) -> str:
        return f"postgresql+asyncpg://postgres:{self.password}@127.0.0.1:{self.port}/{database}"


@pytest.fixture(scope="session")
def docker_postgres() -> Iterator[Postgres]:
    executable = docker_command()
    image = os.environ.get("FLOWFORM_API_LATENCY_POSTGRES_IMAGE", "postgres:17")
    password = token_hex(24)
    name = f"flowform-api-latency-{uuid4().hex[:12]}"

    def docker(*arguments: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - explicit user-selected Docker executable; no shell interpolation
            [executable, *arguments], check=check, capture_output=True, text=True, timeout=timeout
        )

    try:
        container = docker(
            "run", "--detach", "--name", name, "--publish", "127.0.0.1::5432", "--env", f"POSTGRES_PASSWORD={password}", image
        ).stdout.strip()
        deadline = time.monotonic() + 45
        # The image's temporary initialization server accepts Unix sockets;
        # TCP readiness waits for the final server after initialization.
        while docker("exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode:
            if time.monotonic() >= deadline:
                pytest.fail("Disposable PostgreSQL did not become ready within 45 seconds")
            time.sleep(0.25)
        port = int(docker("port", container, "5432/tcp").stdout.strip().rsplit(":", 1)[1])
        version = docker("exec", container, "psql", "-U", "postgres", "-Atc", "SHOW server_version").stdout.strip()
        image_id = docker("inspect", container, "--format", "{{.Image}}").stdout.strip()
        yield Postgres(executable, container, password, port, image, version, image_id)
    finally:
        # The generated name belongs to this fixture; anonymous image volumes
        # are removed too. Existing containers/databases are never selected.
        docker("rm", "--force", "--volumes", name, check=False, timeout=30)


class LocalKMS(KMS):
    """Authenticated local wrapping. Optional delay is per simulated KMS call."""

    def __init__(self, delay_ms: float) -> None:
        super().__init__("test", enabled=False)
        self.root = AESGCM(token_bytes(32))
        self.delay_ms = delay_ms
        self.calls: Counter[str] = Counter()

    @asynccontextmanager
    async def connected(self):
        yield self

    async def encrypt(self, key_id: str, plaintext: bytes, context: dict[str, str]) -> tuple[bytes, str]:
        self.calls["encrypt"] += 1
        await asyncio.sleep(self.delay_ms / 1000)
        nonce = token_bytes(12)
        return nonce + self.root.encrypt(nonce, plaintext, json.dumps(context, sort_keys=True).encode()), key_id

    async def decrypt(self, key_arn: str, ciphertext: bytes, context: dict[str, str]) -> bytes:
        self.calls["decrypt"] += 1
        await asyncio.sleep(self.delay_ms / 1000)
        return self.root.decrypt(ciphertext[:12], ciphertext[12:], json.dumps(context, sort_keys=True).encode())


@contextmanager
def http_server(app) -> Generator[str]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=5))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                pytest.fail("Benchmark HTTP server failed to start")
            time.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        assert not thread.is_alive(), "Benchmark HTTP server did not stop"


def survey_data(field_count: int) -> tuple[dict, list[dict]]:
    blocks, answers = [], []
    for index in range(field_count):
        identity = str(UUID(int=index + 100))
        if index % 3 == 0:
            interaction, spec, value = {"kind": "short_text"}, {"type": "string", "required": True}, "A" * 64
        elif index % 3 == 1:
            interaction, spec, value = {"kind": "number"}, {"type": "integer", "required": True, "constraints": {"min": 0, "max": 100}}, 42
        else:
            option = str(UUID(int=index + 10_000))
            interaction = {"kind": "multiple_choice", "options": [{"id": "a", "uuid": option, "label": "Option A"}]}
            spec, value = {"type": "choice_set", "required": True}, [option]
        blocks.append(
            {
                "id": f"block-{index}",
                "type": "input",
                "field": {"id": f"field-{index}", "uuid": identity, "prompt": "Question", "interaction": interaction, "answerSpec": spec},
            }
        )
        answers.append({"field_uuid": identity, "state": "answered", "answer_value": value})
    return {"title": "Latency survey", "sections": [{"id": "main", "title": "Questions", "blocks": blocks}]}, answers
