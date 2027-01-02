"""Route live events through shared subscriptions and one Unix listener per watching worker."""

import asyncio
import logging
import os
import socket
import stat
from collections.abc import Generator
from contextlib import contextmanager, suppress
from hashlib import blake2s
from pathlib import Path
from secrets import randbits

import msgspec
from flowform_cache import SubscriptionRegistry

from app.models.schema.types import ResponseLocator, SurveyId

logger = logging.getLogger(__name__)
type Viewer = asyncio.Queue[bytes]
REFRESH = b'{"type":"refresh"}'
MAX_EVENT = 60 * 1024


def answer_topic(locator: ResponseLocator) -> str:
    return "a" + blake2s(locator, digest_size=16).hexdigest()


def survey_topic(survey_id: SurveyId) -> str:
    return f"s{survey_id}"


def unix_socket() -> socket.socket:
    return socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK)


class LiveUpdates:
    def __init__(self, namespace: str) -> None:
        self.registry = SubscriptionRegistry(namespace)
        self.root = Path("/dev/shm") / ("ff-" + blake2s(namespace.encode(), digest_size=8).hexdigest())  # noqa: S108
        self.viewers: dict[str, set[Viewer]] = {}
        self.sender = unix_socket()

    def publish(self, topic: str, **event: object) -> None:
        """Only encode watched events. Delivery is best effort."""
        try:
            if not (workers := self.registry.watchers(topic)):
                return
            self._check_directory()
            header = topic.encode() + b"\0"
            payload = msgspec.json.encode(event)
            packet = header + (REFRESH if len(header) + len(payload) > MAX_EVENT else payload)
            for worker in workers:
                self._send(topic, worker, packet)
        except OSError:
            logger.warning("Live update was not delivered", exc_info=True)

    def _send(self, topic: str, worker: int, packet: bytes) -> None:
        path = self.root / str(worker)
        try:
            self.sender.sendto(packet, str(path))
        except BlockingIOError:  # Its socket is full, so it refreshes at its next renewal.
            self.registry.mark_missed(topic, worker)
        except ConnectionRefusedError, FileNotFoundError:  # The worker is gone.
            path.unlink(missing_ok=True)
            self.registry.unsubscribe(topic, worker)

    @contextmanager
    def subscribe(self, topic: str) -> Generator[Viewer]:
        if not self.viewers:
            self._open()
        queue = asyncio.Queue[bytes](maxsize=8)
        viewers = self.viewers.setdefault(topic, set())
        viewers.add(queue)
        try:
            self.renew(topic)
            yield queue
        finally:
            viewers.remove(queue)
            if not viewers:
                del self.viewers[topic]
                with suppress(OSError):  # The lease expires by itself.
                    self.registry.unsubscribe(topic, self.worker)
            if not self.viewers:
                self._close()

    def renew(self, topic: str) -> None:
        if self.registry.subscribe(topic, self.worker):
            self._deliver(topic)

    def _deliver(self, topic: str, payload: bytes | None = None) -> None:
        for viewer in self.viewers.get(topic, ()):
            if payload is None or viewer.full():
                # A refetch supersedes all queued updates for this viewer.
                while not viewer.empty():
                    viewer.get_nowait()
                viewer.put_nowait(REFRESH)
            else:
                viewer.put_nowait(payload)

    def _open(self) -> None:
        self.root.mkdir(mode=0o700, exist_ok=True)
        self._check_directory()
        self.worker = randbits(64)
        self.listener = unix_socket()
        self.listener.bind(str(self.root / str(self.worker)))
        asyncio.get_running_loop().add_reader(self.listener, self._receive)

    def _close(self) -> None:
        asyncio.get_running_loop().remove_reader(self.listener)
        self.listener.close()
        (self.root / str(self.worker)).unlink(missing_ok=True)

    def _receive(self) -> None:
        with suppress(BlockingIOError):
            topic, _, payload = self.listener.recv(MAX_EVENT).partition(b"\0")
            self._deliver(topic.decode(), payload)

    def _check_directory(self) -> None:
        """Restrict plaintext delivery to the worker UID."""
        info = self.root.lstat()
        if info.st_uid != os.geteuid() or info.st_mode != stat.S_IFDIR | 0o700:
            raise PermissionError("Live sockets require an owner-only directory")
