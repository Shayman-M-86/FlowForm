import asyncio
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from flowform_cache import SubscriptionRegistry
from litestar.exceptions import PermissionDeniedException

from app.features.submissions.services import live
from app.integrations.live import MAX_EVENT, REFRESH, LiveUpdates, answer_topic, survey_topic
from app.models.schema.types import ResponseLocator, SurveyId


def test_cross_worker_routing_and_cleanup():
    namespace = uuid4().hex
    hub = LiveUpdates(namespace)
    topic = answer_topic(ResponseLocator(os.urandom(32)))

    async def run():
        first = hub.subscribe(topic)
        first_queue = first.__enter__()
        with hub.subscribe(topic) as second, hub.subscribe(survey_topic(SurveyId(1))) as metadata:
            assert len(list(hub.root.iterdir())) == 1
            assert hub.registry.watchers(topic) == [hub.worker]
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                "import sys; from app.integrations.live import LiveUpdates; LiveUpdates(sys.argv[1]).publish(sys.argv[2], type='snapshot', answers=[42])",
                namespace,
                topic,
            )
            assert await process.wait() == 0
            assert json.loads(await asyncio.wait_for(second.get(), 2)) == {"type": "snapshot", "answers": [42]}
            assert not first_queue.empty() and metadata.empty()
            first.__exit__(None, None, None)
            hub.publish(topic, type="snapshot", value="x" * MAX_EVENT)
            assert await asyncio.wait_for(second.get(), 2) == REFRESH
        assert not hub.viewers
        hub.root.rmdir()
        hub.registry.unlink()

    asyncio.run(run())


def test_full_socket_refreshes_viewers_at_next_renewal():
    hub = LiveUpdates(uuid4().hex)

    async def run():
        with hub.subscribe("s1") as viewer:
            # Nothing is received until this coroutine yields, so the socket fills.
            for _ in range(2_000):
                hub.publish("s1", type="started", padding="x" * 1_000)
            hub.renew("s1")
            assert viewer.get_nowait() == REFRESH
            hub.renew("s1")
            assert viewer.empty()
        hub.root.rmdir()
        hub.registry.unlink()

    asyncio.run(run())


def test_crashed_worker_registration_is_pruned():
    namespace = uuid4().hex
    hub = LiveUpdates(namespace)
    subprocess.run(  # noqa: S603 - fixed test program with generated namespace
        [
            sys.executable,
            "-c",
            """
import asyncio, os, sys
from app.integrations.live import LiveUpdates
async def run():
    with LiveUpdates(sys.argv[1]).subscribe("s1"):
        os._exit(0)
asyncio.run(run())
""",
            namespace,
        ],
        check=True,
    )
    assert hub.registry.watchers("s1")
    hub.publish("s1", type="started")
    assert not hub.registry.watchers("s1")
    hub.registry.unlink()
    hub.root.rmdir()


def test_stream_checks_permissions_and_disconnects(monkeypatch):
    hub = LiveUpdates(uuid4().hex)
    service = live.LiveService(hub, AsyncMock(), AsyncMock(), AsyncMock())
    request = Mock(auth={"exp": time.time() + 60}, route_handler=object())
    monkeypatch.setattr(live, "require_permission", AsyncMock(side_effect=PermissionDeniedException))

    async def run():
        stream = service.events(request, "s1")
        assert await anext(stream) == b'{"type":"ready"}'
        monkeypatch.setattr(live, "time", SimpleNamespace(time=time.time, monotonic=lambda: time.monotonic() + 31))
        hub.publish("s1", type="completed")
        assert await asyncio.wait_for(anext(stream), 2) == b'{"type":"denied"}'
        await stream.aclose()
        assert not hub.viewers
        hub.root.rmdir()
        hub.registry.unlink()

    asyncio.run(run())


def test_live_requires_fresh_access(feature_client, granted):
    path = "/api/v1/projects/1/surveys/2/submissions/live"
    assert feature_client.get(path).status_code == 401
    assert feature_client.get(path, headers={"Authorization": f"Bearer {uuid4()}"}).status_code == 403


def test_live_http_stream_is_scoped(feature_client, granted, monkeypatch):
    granted.add("submission:view")
    session_id = uuid4()

    async def open_stream(self, project_id, survey_id, selected, request):
        assert (project_id, survey_id, selected) == (1, 2, session_id)
        request.auth["exp"] = time.time() + 0.1
        return self.events(request, "s2")

    monkeypatch.setattr(live.LiveService, "open", open_stream)
    result = feature_client.get(
        f"/api/v1/projects/1/surveys/2/submissions/live?session_id={session_id}", headers={"Authorization": f"Bearer {uuid4()}"}
    )
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("text/event-stream")
    assert "no-store" in result.headers["cache-control"]
    assert result.content == b'data: {"type":"ready"}\r\n\r\n'


def test_registry_renews_and_reuses_slots_without_evicting_active_viewers(key_cache_namespace):

    registry = SubscriptionRegistry(key_cache_namespace)
    for worker in range(64):
        registry.subscribe("s1", worker)
    registry.subscribe("s1", 1)
    with pytest.raises(OSError, match="bucket is full"):
        registry.subscribe("s1", 64)
    registry.unsubscribe("s1", 1)
    registry.subscribe("s1", 64)
    assert sorted(registry.watchers("s1")) == [0, *range(2, 65)]
