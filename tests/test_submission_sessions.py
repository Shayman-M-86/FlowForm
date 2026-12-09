"""Issuance, completion and recovery with real crypto and an in-memory KMS double."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_bytes
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.snapshots import encrypt_snapshot
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.respondents.errors import LinkAlreadyUsedError
from app.features.submission_results import repository as result_repository
from app.features.submission_results.service import ResultService
from app.features.submission_sessions import repository, service
from app.features.submission_sessions.errors import SnapshotRevisionError
from app.features.submission_sessions.schemas import CompleteSessionRequest, StartSessionRequest
from app.integrations.kms import KMS
from app.models.orm import EncryptedResponse
from app.models.schema.survey_document.validation.submissions import SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import ProjectId, SnapshotRevision, SurveyId, SurveyKeyVersionId
from app.repositories import responses
from app.workers.submission_cleanup import cleanup_batch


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


@pytest.fixture
def issued(monkeypatch, transaction, credential):
    kms = MemoryKMS()
    keys = SurveyKeys(kms, "test", "encryption-arn", "linkage-arn")
    rows = {}
    survey = SimpleNamespace(id=2, project_id=1, default_response_store_id=3)
    content = SurveyContent(title="Study", sections=[])
    version = SimpleNamespace(id=4, content=content)
    link = SimpleNamespace(id=UUID(int=5), assigned_subject_id=UUID(int=6))
    subject = SimpleNamespace(id=UUID(int=6), subject_code="subject")

    async def create_session(session, record):
        rows["record"] = record

    async def insert_key(session, key):
        rows["key"] = key
        return key

    store = SimpleNamespace(id=3, connection_reference={"bind_key": "response"})
    entry = SimpleNamespace(survey=survey, version=version, link=link, store=store, key=None, target=subject, identity=None)
    monkeypatch.setattr(service, "resolve_entry", AsyncMock(return_value=(entry, version, content, store)))
    monkeypatch.setattr(service, "resolve_subject", AsyncMock(return_value=(subject, "recognition")))
    monkeypatch.setattr(repository, "active_key", AsyncMock(return_value=None))
    monkeypatch.setattr(repository, "next_key_version", AsyncMock(return_value=SurveyKeyVersionId(1)))
    monkeypatch.setattr(repository, "insert_key", insert_key)
    monkeypatch.setattr(repository, "create_session", create_session)

    async def mark_completed(session, session_id, revision, completed_at):
        rows["record"].session_status = "completed"
        rows["record"].completion_revision = revision
        rows["record"].completed_at = completed_at

    monkeypatch.setattr(repository, "mark_completed", mark_completed)
    issuer = credential.issuer
    session_service = service.SessionService(keys, issuer, ResponseRecovery(keys, "response"))
    result, recognition = asyncio.run(
        session_service.start(transaction, None, StartSessionRequest(access={"type": "link_token", "token": "A" * 43}), None)
    )
    return SimpleNamespace(
        **rows, service=session_service, keys=keys, kms=kms, response=result, recognition=recognition, verifier=credential.verifier
    )


def test_start_commits_core_with_protected_material(issued, transaction):
    assert transaction.outcome == "committed"
    assert issued.recognition == "recognition"
    assert len(issued.record.session_public_key) == 1216
    assert len(issued.record.protected_private_key) == 1232
    assert len(issued.record.protected_response_locator) == 60
    assert issued.record.completion_token_hash == sha256(issued.response.completion_token.encode()).hexdigest()
    assert issued.response.completion_token not in repr(issued.record)
    assert issued.kms.opens == ["flowform:survey-linkage-key"]
    assert issued.record.key_version == issued.key.version


def test_start_uses_the_key_a_concurrent_start_inserted_first(issued, monkeypatch, transaction):
    active_key = AsyncMock(return_value=issued.key)
    create_session = AsyncMock()
    monkeypatch.setattr(repository, "active_key", active_key)
    monkeypatch.setattr(repository, "insert_key", AsyncMock(return_value=None))
    monkeypatch.setattr(repository, "create_session", create_session)
    asyncio.run(issued.service.start(transaction, None, StartSessionRequest(access={"type": "link_token", "token": "A" * 43}), None))
    assert active_key.await_count == 1 and transaction.outcome == "committed"
    record = create_session.await_args_list[0].args[1]
    assert record.key_version == issued.key.version and record.session_public_key != issued.record.session_public_key


@pytest.mark.parametrize("assigned,claimed,error", [(True, True, None), (True, False, LinkAlreadyUsedError), (False, None, None)])
def test_entry_claims_only_an_assigned_link_with_one_conditional_write(monkeypatch, assigned, claimed, error):
    link = SimpleNamespace(id=UUID(int=5), assigned_subject_id=UUID(int=6) if assigned else None)
    store = SimpleNamespace(connection_reference={"bind_key": "response"})
    entry = SimpleNamespace(link=link, survey=SimpleNamespace(id=2), version=SimpleNamespace(id=4), store=store, assigned_user_id=None)
    monkeypatch.setattr(repository, "get_entry", AsyncMock(return_value=entry))
    monkeypatch.setattr(service, "validate_entry", lambda survey, version, *args: (version, "content"))
    consume = AsyncMock(return_value=link.id if claimed else None)
    monkeypatch.setattr(repository, "consume_link", consume)
    request = StartSessionRequest(access={"type": "link_token", "token": "A" * 43})
    if error:
        with pytest.raises(error):
            asyncio.run(service.resolve_entry(None, None, request, None))  # type: ignore[arg-type]
    else:
        resolved, version, content, resolved_store = asyncio.run(service.resolve_entry(None, None, request, None))  # type: ignore[arg-type]
        assert resolved.link is link and version is entry.version and content == "content" and resolved_store is store
    assert consume.await_count == (1 if assigned else 0)


def test_full_recovery_survives_reconstructing_capabilities(issued):
    recovery = ResponseRecovery(SurveyKeys(issued.kms, "test", None, None), "response")
    locator = asyncio.run(recovery.locator(issued.record, issued.key))
    snapshot = SubmissionSnapshot(answers=[])
    payload = encrypt_snapshot(snapshot, issued.record.session_public_key, issued.record.protocol_version, "response", locator, 12)
    row = EncryptedResponse(
        protocol_version=issued.record.protocol_version, response_locator=locator, revision=SnapshotRevision(12), encrypted_payload=payload
    )
    assert asyncio.run(recovery.decrypt(issued.record, issued.key, row, locator)) == snapshot
    assert "flowform:survey-private-key" in issued.kms.opens


def test_completion_checks_revision_and_is_idempotent_without_revoking_writes(issued, monkeypatch, transaction):
    monkeypatch.setattr(repository, "lock_completion", AsyncMock(return_value=issued.record))
    monkeypatch.setattr(repository, "get_key", AsyncMock(return_value=issued.key))
    monkeypatch.setattr(responses, "revision", AsyncMock(return_value=(1, 12)))
    data = CompleteSessionRequest(completion_token=issued.response.completion_token, revision="12")
    response_transaction = type(transaction)()
    first = asyncio.run(issued.service.complete(transaction, response_transaction, data))
    again = asyncio.run(issued.service.complete(transaction, response_transaction, data))
    assert first == again and first.revision == "12"
    assert issued.verifier.verify(issued.response.submission_token).protocol_version == 1
    assert issued.record.session_status == "completed"
    assert "flowform:survey-private-key" not in issued.kms.opens


def test_completion_does_not_claim_an_unobserved_revision(issued, monkeypatch, transaction):
    monkeypatch.setattr(repository, "lock_completion", AsyncMock(return_value=issued.record))
    monkeypatch.setattr(repository, "get_key", AsyncMock(return_value=issued.key))
    monkeypatch.setattr(responses, "revision", AsyncMock(return_value=(1, 15)))
    with pytest.raises(SnapshotRevisionError):
        asyncio.run(
            issued.service.complete(
                transaction, type(transaction)(), CompleteSessionRequest(completion_token=issued.response.completion_token, revision="12")
            )
        )
    assert transaction.outcome == "rolled back" and issued.record.session_status == "in_progress"


def test_result_without_snapshot_does_not_open_private_keys(issued, monkeypatch, transaction):
    material = SimpleNamespace(
        SubmissionSession=issued.record, SurveyKeyVersion=issued.key, SurveyVersion=SimpleNamespace(content=SurveyContent(title="Study", sections=[]))
    )
    monkeypatch.setattr(result_repository, "get_material", AsyncMock(return_value=material))
    monkeypatch.setattr(responses, "get_response", AsyncMock(return_value=None))
    result = asyncio.run(
        ResultService(ResponseRecovery(issued.keys, "response")).get(transaction, type(transaction)(), ProjectId(1), SurveyId(2), issued.record.id)
    )
    assert result.snapshot is None and result.revision is None
    assert "flowform:survey-private-key" not in issued.kms.opens


def test_start_unconfigured_fails_without_database_work(feature_client):
    response = feature_client.post("/respondent/submission-sessions", json={"access": {"type": "public_slug", "public_slug": "study"}})
    assert response.status_code == 503


def test_result_routes_require_current_plaintext_permission(feature_client, granted):
    path = "/projects/1/surveys/2/submissions"
    assert feature_client.get(path).status_code == 401
    assert feature_client.get(path, headers={"Authorization": "Bearer machine"}).status_code == 403
    assert feature_client.get(path, headers={"Authorization": f"Bearer {UUID(int=1)}"}).status_code == 403


def test_cleanup_preserves_recovery_material_until_response_deletion_commits(issued, monkeypatch, transaction):
    core, response = type(transaction)(), type(transaction)()
    issued.record.expires_at = datetime.now(UTC) - timedelta(days=31)
    material = SimpleNamespace(SubmissionSession=issued.record, SurveyKeyVersion=issued.key)
    query_result = SimpleNamespace(all=lambda: [material])
    core.execute = AsyncMock(side_effect=[query_result, RuntimeError("core deletion failed")])
    delete_response = AsyncMock()
    monkeypatch.setattr(responses, "delete_response", delete_response)
    recovery = ResponseRecovery(issued.keys, "response")
    cutoff = datetime.now(UTC) - timedelta(days=30)
    with pytest.raises(RuntimeError, match="core deletion failed"):
        asyncio.run(cleanup_batch(core, response, recovery, cutoff, 25))
    assert response.outcome == "committed" and core.outcome == "rolled back"
    core.execute = AsyncMock(side_effect=[query_result, None])
    assert asyncio.run(cleanup_batch(core, response, recovery, cutoff, 25)) == 1
    assert delete_response.await_count == 2
    assert "flowform:survey-private-key" not in issued.kms.opens
