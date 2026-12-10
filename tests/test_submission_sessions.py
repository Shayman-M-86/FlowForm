"""Issuance, completion and recovery with real crypto and an in-memory KMS double."""

import asyncio
import dataclasses
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_bytes
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import msgspec
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr, ValidationError

from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.snapshots import encrypt_snapshot
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.survey_access.tokens import SurveyAccess, SurveyAccessGrant
from app.features.respondent.errors import LinkAlreadyUsedError, SnapshotRevisionError
from app.features.respondent.repositories import sessions as repository
from app.features.respondent.schemas import CompleteSessionRequest, StartSessionRequest
from app.features.respondent.services import sessions as service
from app.features.submissions import repository as result_repository
from app.features.submissions.service import ResultService
from app.integrations.kms import KMS
from app.models.orm import EncryptedResponse
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.validation.submissions import SubmissionSnapshot
from app.models.schema.types import ProjectId, SnapshotRevision, SubjectId, SurveyId, SurveyKeyVersionId, SurveyLinkId, SurveyVersionId
from app.repositories import responses
from app.workers.submission_cleanup import cleanup_batch

# A published document as Postgres returns jsonb text.
STORED_DOCUMENT = '{"title": "Study", "sections": []}'


def grant(subject_id: Any, link_id: Any, single_use: bool) -> SurveyAccessGrant:
    """Access to version 4 of survey 2 in project 1."""
    return SurveyAccessGrant(
        ProjectId(1), SurveyId(2), SurveyVersionId(4), SubjectId(subject_id), None, SurveyLinkId(link_id) if link_id else None, single_use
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


@pytest.fixture
def issued(monkeypatch, transaction, credential):
    kms = MemoryKMS()
    keys = SurveyKeys(kms, "test", "encryption-arn", "linkage-arn")
    rows = {}
    survey = SimpleNamespace(id=2, project_id=1, default_response_store_id=3)
    version = SimpleNamespace(id=4)
    link = SimpleNamespace(id=UUID(int=5), assigned_subject_id=UUID(int=6))
    subject = SimpleNamespace(id=UUID(int=6), subject_code="subject")

    async def create_session(session, record):
        rows["record"] = record

    async def insert_key(session, key):
        rows["key"] = key
        return key

    store = SimpleNamespace(id=3, connection_reference={"bind_key": "response"})
    entry = repository.StartContext(survey=survey, version=version, content_json=STORED_DOCUMENT, store=store, key=None, subject=subject)  # type: ignore[arg-type]
    monkeypatch.setattr(repository, "get_start_context", AsyncMock(return_value=entry))
    monkeypatch.setattr(repository, "consume_link", AsyncMock(return_value=link.id))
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
    access = SurveyAccess(SecretStr("s" * 32))
    access_token = access.issue(grant(subject.id, link.id, True), None).token
    request = StartSessionRequest(access_token=access_token)
    session_service = service.SessionService(access, keys, issuer, ResponseRecovery(keys, "response"))
    result = asyncio.run(session_service.start(transaction, None, request))
    return SimpleNamespace(
        **rows, service=session_service, keys=keys, kms=kms, response=result, request=request, context=entry, verifier=credential.verifier
    )


def test_start_commits_core_with_protected_material(issued, transaction):
    assert transaction.outcome == "committed"
    assert issued.record.project_subject_id == issued.context.subject.id
    assert len(issued.record.session_public_key) == 1216
    assert len(issued.record.protected_private_key) == 1232
    assert len(issued.record.protected_response_locator) == 60
    assert issued.record.completion_token_hash == sha256(issued.response.completion_token.encode()).hexdigest()
    assert issued.response.completion_token not in repr(issued.record)
    assert issued.kms.opens == ["flowform:survey-linkage-key"]
    assert issued.record.key_version == issued.key.version


def test_start_validates_the_document_but_does_not_send_it_again(issued, monkeypatch, transaction):
    # Resolution already gave the document of the version the access token pins.
    assert set(msgspec.structs.asdict(issued.response)) == {
        "status",
        "started_at",
        "expires_at",
        "subject_code",
        "submission_token",
        "completion_token",
    }
    invalid = dataclasses.replace(issued.context, content_json='{"title": "", "sections": []}')
    monkeypatch.setattr(repository, "get_start_context", AsyncMock(return_value=invalid))
    with pytest.raises(ValidationError):
        asyncio.run(issued.service.start(transaction, None, issued.request))
    assert transaction.outcome == "rolled back"


def test_start_uses_the_key_a_concurrent_start_inserted_first(issued, monkeypatch, transaction):
    active_key = AsyncMock(return_value=issued.key)
    create_session = AsyncMock()
    monkeypatch.setattr(repository, "active_key", active_key)
    monkeypatch.setattr(repository, "insert_key", AsyncMock(return_value=None))
    monkeypatch.setattr(repository, "create_session", create_session)
    asyncio.run(issued.service.start(transaction, None, issued.request))
    assert active_key.await_count == 1 and transaction.outcome == "committed"
    record = create_session.await_args_list[0].args[1]
    assert record.key_version == issued.key.version and record.session_public_key != issued.record.session_public_key


@pytest.mark.parametrize("assigned,claimed,error", [(True, True, None), (True, False, LinkAlreadyUsedError), (False, None, None)])
def test_entry_claims_only_an_assigned_link_with_one_conditional_write(issued, monkeypatch, transaction, assigned, claimed, error):
    previous = issued.service.access.verify(issued.request.access_token, None)
    access_token = issued.service.access.issue(grant(previous.subject_id, previous.link_id, assigned), None).token
    consume = AsyncMock(return_value=previous.link_id if claimed else None)
    create_session = AsyncMock()
    monkeypatch.setattr(repository, "consume_link", consume)
    monkeypatch.setattr(repository, "create_session", create_session)
    request = StartSessionRequest(access_token=access_token)
    if error:
        with pytest.raises(error):
            asyncio.run(issued.service.start(transaction, None, request))
        assert transaction.outcome == "rolled back"
    else:
        asyncio.run(issued.service.start(transaction, None, request))
        assert create_session.await_args_list[0].args[1].survey_version_id == issued.context.version.id
        assert transaction.outcome == "committed"
    assert consume.await_count == (1 if assigned else 0)
    assert create_session.await_count == 1


def test_full_recovery_survives_reconstructing_capabilities(issued):
    recovery = ResponseRecovery(SurveyKeys(issued.kms, "test", None, None), "response")
    locator = asyncio.run(recovery.locator(issued.record, issued.key))
    snapshot = SubmissionSnapshot(answers=[])
    payload = encrypt_snapshot(snapshot, issued.record.session_public_key, issued.record.protocol_version, "response", locator, 12)
    row = EncryptedResponse(
        protocol_version=issued.record.protocol_version, response_locator=locator, revision=SnapshotRevision(12), encrypted_payload=payload
    )
    assert asyncio.run(recovery.decrypt(issued.record, issued.key, row, locator)) == snapshot.model_dump(mode="json")
    assert "flowform:survey-private-key" in issued.kms.opens


def test_completion_checks_revision_and_is_idempotent_without_revoking_writes(issued, monkeypatch, transaction):
    monkeypatch.setattr(
        repository, "lock_completion", AsyncMock(return_value=SimpleNamespace(SubmissionSession=issued.record, SurveyKeyVersion=issued.key))
    )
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
    monkeypatch.setattr(
        repository, "lock_completion", AsyncMock(return_value=SimpleNamespace(SubmissionSession=issued.record, SurveyKeyVersion=issued.key))
    )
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
        SubmissionSession=issued.record,
        SurveyKeyVersion=issued.key,
        SurveyVersion=SimpleNamespace(version_number=1, content=SurveyContent(title="Study", sections=[])),
    )
    monkeypatch.setattr(result_repository, "get_material", AsyncMock(return_value=material))
    monkeypatch.setattr(responses, "get_response", AsyncMock(return_value=None))
    result = asyncio.run(
        ResultService(ResponseRecovery(issued.keys, "response")).get(transaction, type(transaction)(), ProjectId(1), SurveyId(2), issued.record.id)
    )
    assert result.snapshot is None and result.revision is None
    assert "flowform:survey-private-key" not in issued.kms.opens


def test_start_unconfigured_fails_without_database_work(feature_client):
    access = SurveyAccess(SecretStr("test-only-permission-signing-key-32-bytes"))
    token = access.issue(grant(UUID(int=6), None, False), None).token
    response = feature_client.post("/respondent/submission-sessions", json={"access_token": token})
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
