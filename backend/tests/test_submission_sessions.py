"""Issuance, completion and recovery with real crypto and an in-memory KMS double."""

import asyncio
import json
import random
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_bytes
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import msgspec
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flowform_cache import public_keys_digest
from pydantic import SecretStr

from app.capabilities.encryption.errors import MalformedKeyMaterialError
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.snapshots import encrypt_snapshot
from app.capabilities.encryption.survey_keys import LINKAGE_PURPOSE, SurveyKeys
from app.capabilities.survey_access.errors import InvalidSurveyAccessError, SurveyAccessAccountError
from app.capabilities.survey_access.tokens import SurveyAccess, SurveyAccessGrant
from app.features.respondent.errors import LinkAlreadyUsedError, SnapshotRevisionError, SurveyUnavailableError
from app.features.respondent.repositories import sessions as repository
from app.features.respondent.schemas import CompleteSessionRequest, SaveSnapshotRequest, StartSessionRequest
from app.features.respondent.services import sessions as service
from app.features.respondent.services.snapshots import SnapshotService
from app.features.submissions import repository as result_repository
from app.features.submissions.service import ResultService
from app.features.submissions.services.export import batch_snapshots
from app.features.submissions.services.live import LiveService
from app.features.surveys.services.compilation import compile_claim
from app.helpers import decode_base64url, encode_base64url
from app.integrations.kms import KMS
from app.integrations.live import LiveUpdates
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.stored_response import StoredResponse
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import (
    ProjectId,
    ResponseStoreId,
    SnapshotRevision,
    SubjectId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyVersionId,
    UserId,
)
from app.repositories import responses
from app.workers.submission_cleanup import cleanup_batch
from tests.conftest import Transaction, connection


def grant(subject_id: Any, link_id: Any, single_use: bool, key: Any = None, definitions: str = "compiled") -> SurveyAccessGrant:
    """Access to version 4 of survey 2 in project 1, naming ``key``'s public keys."""
    digest = (
        encode_base64url(public_keys_digest(key.survey_id, key.version, key.protocol_version, key.public_key, key.linkage_public_key))
        if key is not None
        else "unresolved"
    )
    return SurveyAccessGrant(
        project_id=ProjectId(1),
        survey_id=SurveyId(2),
        version_id=SurveyVersionId(4),
        user_id=None,
        response_store_id=ResponseStoreId(3),
        assigned_subject_id=SubjectId(subject_id) if single_use else None,
        link_id=SurveyLinkId(link_id) if link_id else None,
        key_version=key.version if key is not None else SurveyKeyVersionId(1),
        public_keys_digest=digest,
        answer_definitions=definitions,
    )


class MemoryKMS(KMS):
    """Authenticates KMS contexts, including purposes, without calling AWS."""

    def __init__(self):
        self.root = AESGCM(token_bytes(32))
        self.opens = []

    async def encrypt(self, key_id, plaintext, context):
        nonce = token_bytes(12)
        return nonce + self.root.encrypt(nonce, plaintext, json.dumps(context, sort_keys=True).encode()), key_id

    async def decrypt(self, key_arn, ciphertext, context):
        self.opens.append(context["purpose"])
        return self.root.decrypt(ciphertext[:12], ciphertext[12:], json.dumps(context, sort_keys=True).encode())


def stored_session(access, record):
    return SimpleNamespace(
        **msgspec.structs.asdict(record),
        project_id=access.project_id,
        survey_id=access.survey_id,
        survey_version_id=access.version_id,
        response_store_id=access.response_store_id,
        key_version=access.key_version,
        link_id=access.link_id,
        project_subject_id=access.assigned_subject_id,
        session_status="in_progress",
        completed_at=None,
        completion_revision=None,
    )


@pytest.fixture
def issued(monkeypatch, transaction, credential, survey_key_cache):
    kms = MemoryKMS()
    keys = SurveyKeys(kms, "test", "encryption-arn", "linkage-arn")
    rows: dict[str, Any] = {}
    # Publishing compiled the version's answer definitions.
    version = SimpleNamespace(id=4, answer_definitions=credential.claim)
    link = SimpleNamespace(id=UUID(int=5), assigned_subject_id=UUID(int=6))
    subject = SimpleNamespace(id=UUID(int=6), subject_code="subject")

    async def create_session(session, access, record):
        rows["record"] = stored_session(access, record)
        return subject.subject_code

    # Publishing created the survey's key; resolution cached its public keys.
    key = rows["key"] = asyncio.run(keys.create(SurveyId(2), SurveyKeyVersionId(1)))
    survey_key_cache.insert(key.survey_id, key.version, key.protocol_version, key.public_key, key.linkage_public_key)
    store = SimpleNamespace(id=3, connection_reference={"bind_key": "response"})
    entry = (store, subject.subject_code)
    lookup = AsyncMock(return_value=rows["key"])
    monkeypatch.setattr(repository, "get_public_keys", lookup)
    monkeypatch.setattr(repository, "create_session", create_session)

    async def mark_completed(session, session_id, revision, completed_at):
        rows["record"].session_status = "completed"
        rows["record"].completion_revision = revision
        rows["record"].completed_at = completed_at
        return True

    monkeypatch.setattr(repository, "mark_completed", mark_completed)
    access = SurveyAccess(SecretStr("s" * 32))
    access_token = access.issue(grant(subject.id, link.id, True, rows["key"], version.answer_definitions), None)[0]
    request = StartSessionRequest(access_token=access_token)
    session_service = service.SessionService(access, credential.issuer, ResponseRecovery(keys, "response"))
    result = asyncio.run(session_service.start(transaction, None, survey_key_cache, request))
    return SimpleNamespace(
        **rows,
        version=version,
        subject=subject,
        service=session_service,
        keys=keys,
        kms=kms,
        cache=survey_key_cache,
        lookup=lookup,
        response=result,
        request=request,
        context=entry,
        verifier=credential.verifier,
    )


def test_start_commits_core_with_protected_material_without_kms(issued, transaction):
    assert transaction.outcome == "committed"
    assert issued.record.project_subject_id == issued.subject.id
    assert len(issued.record.session_public_key) == 1216
    assert len(issued.record.protected_private_key) == 1232
    # Hybrid HPKE to PK_link: enc (1,120) || locator (32) || tag (16).
    assert len(issued.record.protected_response_locator) == 1168
    assert issued.record.completion_token_hash == sha256(issued.response.completion_token.encode()).hexdigest()
    assert issued.response.completion_token not in repr(issued.record)
    # Only public keys: no secret is opened and, on a cache hit, no key is read.
    assert issued.kms.opens == []
    issued.lookup.assert_not_awaited()
    assert issued.record.key_version == issued.key.version
    # The credential carries what publishing compiled, as resolution signed it; the response carries no document.
    assert set(msgspec.structs.asdict(issued.response)) == {
        "status",
        "started_at",
        "expires_at",
        "subject_code",
        "submission_token",
        "completion_token",
    }
    claims = issued.verifier.profile.verify(issued.response.submission_token)
    assert claims.answer_definitions == issued.version.answer_definitions


def test_start_refuses_before_writing(issued, monkeypatch):
    access = grant(UUID(int=6), None, False, issued.key)
    bound = msgspec.structs.replace(access, user_id=UserId(UUID(int=8)))
    request = StartSessionRequest(access_token=issued.service.access.issue(bound, None)[0])
    create_session = AsyncMock()
    monkeypatch.setattr(repository, "create_session", create_session)
    for caller in [None, UUID(int=9)]:
        with pytest.raises(SurveyAccessAccountError):
            asyncio.run(issued.service.start(Transaction(), caller, issued.cache, request))
    create_session.assert_not_awaited()

    issued.cache.delete(issued.key.survey_id, issued.key.version)
    for stored, error in [
        (None, SurveyUnavailableError),
        (asyncio.run(issued.keys.create(SurveyId(2), SurveyKeyVersionId(1))), MalformedKeyMaterialError),
    ]:
        monkeypatch.setattr(repository, "get_public_keys", AsyncMock(return_value=stored))
        transaction = Transaction()
        with pytest.raises(error):
            asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
        assert transaction.outcome == "rolled back"
    create_session.assert_not_awaited()

    monkeypatch.setattr(repository, "get_public_keys", issued.lookup)
    write, transaction = AsyncMock(side_effect=LinkAlreadyUsedError), Transaction()
    monkeypatch.setattr(repository, "create_session", write)
    with pytest.raises(LinkAlreadyUsedError):
        asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
    assert transaction.outcome == "rolled back" and write.await_count == 1, "a failed atomic write rolls back"


def signed_digest(issued) -> str:
    return issued.service.access.verify(issued.request.access_token).public_keys_digest


def test_a_cache_miss_reads_the_signed_keys_and_caches_them_again(issued):
    identifier = (issued.key.survey_id, issued.key.version)
    for cached in ["evicted", "substituted"]:
        if cached == "evicted":
            issued.cache.delete(*identifier)
        else:
            # Another writer's bytes under the signed name: their digest differs, so they are a miss.
            attacker = asyncio.run(issued.keys.create(SurveyId(2), SurveyKeyVersionId(1)))
            issued.cache.insert(attacker.survey_id, attacker.version, attacker.protocol_version, attacker.public_key, attacker.linkage_public_key)
        issued.lookup.reset_mock()
        issued.kms.opens.clear()
        transaction = Transaction()
        asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
        issued.lookup.assert_awaited_once_with(transaction, SurveyId(2), SurveyKeyVersionId(1))
        assert issued.cache.get(*identifier, expected_digest=decode_base64url(signed_digest(issued))) == (
            issued.key.protocol_version,
            issued.key.public_key,
            issued.key.linkage_public_key,
        )
        # The session's locator opens under the signed key's SK_link.
        asyncio.run(ResponseRecovery(issued.keys, "response").locator(issued.record, issued.key))
        assert transaction.outcome == "committed" and issued.kms.opens == [LINKAGE_PURPOSE], cached


def test_full_recovery_survives_reconstructing_capabilities(issued):
    recovery = ResponseRecovery(SurveyKeys(issued.kms, "test", None, None), "response")
    locator = asyncio.run(recovery.locator(issued.record, issued.key))
    snapshot = SubmissionSnapshot(answers=())
    payload = encrypt_snapshot(snapshot, issued.record.session_public_key, issued.record.protocol_version, "response", locator, 12)
    row = StoredResponse(
        protocol_version=issued.record.protocol_version, response_locator=locator, revision=SnapshotRevision(12), encrypted_payload=payload
    )
    assert asyncio.run(recovery.decrypt(issued.record, issued.key, row, locator)) == SubmissionSnapshot(answers=())
    assert "flowform:survey-private-key" in issued.kms.opens


def test_completion_checks_the_revision_and_is_idempotent_without_revoking_writes(issued, monkeypatch):
    issued.record.linkage_key = issued.key
    monkeypatch.setattr(repository, "get_completion", AsyncMock(return_value=issued.record))
    data = CompleteSessionRequest(completion_token=issued.response.completion_token, revision="12")
    monkeypatch.setattr(responses, "revision", AsyncMock(return_value=(1, 15)))
    transaction = Transaction()
    with pytest.raises(SnapshotRevisionError):
        asyncio.run(issued.service.complete(connection(transaction), connection(Transaction()), data))
    assert transaction.outcome is None and issued.record.session_status == "in_progress", "an unobserved revision is not claimed"

    monkeypatch.setattr(responses, "revision", AsyncMock(return_value=(1, 12)))
    first, again = (asyncio.run(issued.service.complete(connection(Transaction()), connection(Transaction()), data)) for _ in range(2))
    assert first == again and first.revision == "12"
    assert issued.verifier.verify(issued.response.submission_token)[0] == 1
    assert issued.record.session_status == "completed"
    assert "flowform:survey-private-key" not in issued.kms.opens


def test_result_without_snapshot_does_not_open_private_keys(issued, monkeypatch, transaction):
    material = SimpleNamespace(**vars(issued.record), key=issued.key, version_number=1)
    monkeypatch.setattr(result_repository, "get_material", AsyncMock(return_value=material))
    monkeypatch.setattr(responses, "get_response", AsyncMock(return_value=None))
    result = asyncio.run(
        ResultService(ResponseRecovery(issued.keys, "response")).get(transaction, type(transaction)(), ProjectId(1), SurveyId(2), issued.record.id)
    )
    assert result.snapshot is None and result.revision is None
    assert "flowform:survey-private-key" not in issued.kms.opens


def test_start_unconfigured_fails_without_database_work(feature_client):
    access = SurveyAccess(SecretStr("test-only-permission-signing-key-32-bytes"))
    token = access.issue(grant(UUID(int=6), None, False), None)[0]
    response = feature_client.post("/api/v1/respondent/submission-sessions", json={"access_token": token})
    assert response.status_code == 503


def test_start_accepts_large_access_tokens_without_browser_recognition(feature_client, issued, monkeypatch):
    rng = random.Random(0)  # noqa: S311 - deterministic authored bounds, not cryptographic material
    content = SurveyContent.model_validate(
        {
            "title": "Study",
            "sections": [
                {
                    "id": "section",
                    "title": "Questions",
                    "blocks": [
                        {
                            "id": f"block-{i}",
                            "type": "input",
                            "field": {
                                "id": f"field-{i}",
                                "key": i + 1,
                                "prompt": "Quantity",
                                "interaction": {"kind": "number"},
                                "answerSpec": {"type": "integer", "required": False, "min": 0, "max": rng.randrange(100, 1_000_000)},
                            },
                        }
                        for i in range(500)
                    ],
                }
            ],
        }
    )
    access = msgspec.structs.replace(issued.service.access.verify(issued.request.access_token), answer_definitions=compile_claim(content))
    token = issued.service.access.issue(access, None)[0]
    body = json.dumps({"access_token": token})
    assert len(body) > 4096
    failed = False

    async def start(self, session, user_id, cache, data):
        assert issued.service.access.verify(data.access_token) == access
        if failed:
            raise LinkAlreadyUsedError
        return issued.response

    monkeypatch.setattr(service.SessionService, "start", start)
    post = lambda: feature_client.post("/api/v1/respondent/submission-sessions", content=body, headers={"Content-Type": "application/json"})  # noqa: E731
    response = post()
    assert response.status_code == 201
    assert "set-cookie" not in response.headers
    failed = True
    response = post()
    assert response.status_code == 403 and "set-cookie" not in response.headers


def test_result_routes_require_current_plaintext_permission(feature_client, granted):
    path = "/api/v1/projects/1/surveys/2/submissions"
    assert feature_client.get(path).status_code == 401
    assert feature_client.get(path, headers={"Authorization": "Bearer machine"}).status_code == 403
    assert feature_client.get(path, headers={"Authorization": f"Bearer {UUID(int=1)}"}).status_code == 403


def test_cleanup_preserves_recovery_material_until_response_deletion_commits(issued, monkeypatch, transaction):
    core, response = type(transaction)(), type(transaction)()
    issued.record.expires_at = datetime.now(UTC) - timedelta(days=31)
    core.fetch = AsyncMock(
        return_value=[
            {
                "id": issued.record.id,
                "survey_id": issued.record.survey_id,
                "key_version": issued.record.key_version,
                "protocol_version": issued.record.protocol_version,
                "store_namespace": issued.record.store_namespace,
                "protected_response_locator": issued.record.protected_response_locator,
                "key_protocol_version": issued.key.protocol_version,
                "linkage_kms_key_arn": issued.key.linkage_kms_key_arn,
                "wrapped_linkage_private_key": issued.key.wrapped_linkage_private_key,
            }
        ]
    )
    core.fetchval = AsyncMock(return_value=issued.record.id)
    delete_response = AsyncMock(side_effect=[RuntimeError("response deletion failed"), None])
    monkeypatch.setattr(responses, "delete_response", delete_response)
    recovery = ResponseRecovery(issued.keys, "response")
    cutoff = datetime.now(UTC) - timedelta(days=30)
    with pytest.raises(RuntimeError, match="response deletion failed"):
        asyncio.run(cleanup_batch(core, response, recovery, cutoff, 25))
    assert response.outcome == core.outcome == "rolled back"
    assert asyncio.run(cleanup_batch(core, response, recovery, cutoff, 25)) == 1
    assert response.outcome == core.outcome == "committed"
    core.fetchval = AsyncMock(return_value=None)
    assert asyncio.run(cleanup_batch(core, response, recovery, cutoff, 25)) == 0
    assert delete_response.await_count == 2
    assert "flowform:survey-private-key" not in issued.kms.opens


def test_export_batch_reuses_keys_by_version_without_retaining_them(issued, monkeypatch, transaction):
    records = [(issued.record, issued.key)]
    current = [issued.key]

    async def collect(session, access, record):
        records.append((stored_session(access, record), current[0]))

    monkeypatch.setattr(repository, "create_session", collect)
    asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
    # A rotation: resolution now signs and caches version 2.
    current[0] = key = asyncio.run(issued.keys.create(SurveyId(2), SurveyKeyVersionId(2)))
    issued.cache.insert(key.survey_id, key.version, key.protocol_version, key.public_key, key.linkage_public_key)
    rotated = issued.service.access.issue(grant(issued.subject.id, None, False, key), None)[0]
    asyncio.run(issued.service.start(transaction, None, issued.cache, StartSessionRequest(access_token=rotated)))
    assert records[-1][0].key_version == 2
    recovery = ResponseRecovery(issued.keys, "response")
    snapshot = SubmissionSnapshot(answers=())
    batch: Any = [SimpleNamespace(**vars(record), key=key, linkage_key=key) for record, key in records]
    for with_responses in (True, False):
        stored = {}
        if with_responses:
            for record, key in records:
                locator = asyncio.run(recovery.locator(record, key))
                stored[bytes(locator)] = StoredResponse(
                    response_locator=locator,
                    protocol_version=record.protocol_version,
                    revision=SnapshotRevision(1),
                    encrypted_payload=encrypt_snapshot(snapshot, record.session_public_key, record.protocol_version, "response", locator, 1),
                )
        read = AsyncMock(return_value=stored)
        monkeypatch.setattr(responses, "get_responses", read)
        # A new batch opens each version again. Nothing is cached on the shared capability.
        for _ in range(2):
            issued.kms.opens.clear()
            result = asyncio.run(batch_snapshots(AsyncMock(), recovery, batch))
            assert issued.kms.opens.count(LINKAGE_PURPOSE) == 2
            assert issued.kms.opens.count("flowform:survey-private-key") == (2 if with_responses else 0)
            assert result == ({record.id: snapshot for record, _ in records} if with_responses else {})
        assert read.await_count == 2


@pytest.mark.parametrize("field,value", [("identity", {}), ("single_use", True), ("recognition", {})])
def test_removed_identity_claims_are_rejected(field, value):
    profile = SurveyAccess(SecretStr("s" * 32))
    payload = msgspec.to_builtins(grant(UUID(int=6), None, False))
    payload[field] = value
    with pytest.raises(InvalidSurveyAccessError):
        profile.verify(profile.sign(payload, expires_at=2**31))


@pytest.mark.parametrize(("status", "total"), [(None, 41), ("completed", 30), ("in_progress", 11), ("abandoned", 0)])
def test_session_filter_preserves_survey_counts(transaction, status, total):
    transaction.fetch = AsyncMock(return_value=[])
    now = datetime.now(UTC)
    transaction.fetchrow = AsyncMock(return_value={"completed": 30, "in_progress": 11, "abandoned": 0, "last_activity": now})
    result = asyncio.run(ResultService(AsyncMock()).list(transaction, ProjectId(1), SurveyId(2), 2, 25, status))
    assert transaction.fetch.await_args is not None
    assert transaction.fetch.await_args.args[1:] == (1, 2, 25, 25, status)
    assert result.total == total
    assert result.counts == {"completed": 30, "in_progress": 11, "abandoned": 0}
    assert result.last_activity == now


def test_live_save_during_initial_read_and_reconnect(issued, transaction, monkeypatch):
    hub = LiveUpdates(uuid4().hex)
    database = Mock(acquire=lambda **kwargs: type(transaction)())
    service = LiveService(hub, issued.service.recovery, database, database)
    writer = SnapshotService(issued.verifier, database, hub)
    material = SimpleNamespace(**vars(issued.record), key=issued.key, linkage_key=issued.key, version_number=1)
    monkeypatch.setattr(result_repository, "get_material", AsyncMock(return_value=material))
    stored = None

    async def save(conn, locator, protocol, revision, payload):
        nonlocal stored
        stored = StoredResponse(protocol_version=protocol, response_locator=locator, revision=revision, encrypted_payload=payload)
        return revision

    async def read(conn, locator):
        if stored is None:
            data = msgspec.json.decode(
                json.dumps(
                    {
                        "submission_token": issued.response.submission_token,
                        "revision": "1",
                        "answers": [{"type": "integer", "state": "answered", "field_key": 21, "answer_value": 7}],
                    }
                ),
                type=SaveSnapshotRequest,
            )
            await writer.save(data)
            return None
        return stored

    monkeypatch.setattr(responses, "save_snapshot", save)
    monkeypatch.setattr(responses, "get_response", read)
    request = Mock(auth={"exp": datetime.now(UTC).timestamp() + 60})

    async def next_event(stream):
        payload = await asyncio.wait_for(anext(stream), 2)
        assert isinstance(payload, bytes)
        return json.loads(payload)

    async def run():
        args = (material.project_id, material.survey_id, material.id, request)
        stream = await service.open(*args)
        assert (await next_event(stream))["response"]["snapshot"] is None
        event = await next_event(stream)
        assert set(event) == {"type", "answers", "revision"}
        assert event["answers"][0]["answer_value"] == 7
        assert "flowform:survey-private-key" not in issued.kms.opens
        await stream.aclose()
        resumed = await service.open(*args)
        recovered = (await next_event(resumed))["response"]
        assert recovered["snapshot"]["answers"] == event["answers"]
        assert recovered["revision"] == event["revision"]
        await resumed.aclose()
        hub.root.rmdir()
        hub.registry.unlink()

    asyncio.run(run())
