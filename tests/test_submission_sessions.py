"""Issuance, completion and recovery with real crypto and an in-memory KMS double."""

import asyncio
import json
import random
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
from flowform_cache import public_keys_digest
from pydantic import SecretStr

from app.capabilities.encryption.errors import MalformedKeyMaterialError
from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.snapshots import encrypt_snapshot
from app.capabilities.encryption.survey_keys import LINKAGE_PURPOSE, SurveyKeys
from app.capabilities.survey_access.errors import InvalidSurveyAccessError, SurveyAccessAccountError
from app.capabilities.survey_access.tokens import IdentityPlan, ReuseSubject, SurveyAccess, SurveyAccessGrant
from app.features.respondent.errors import LinkAlreadyUsedError, SnapshotRevisionError, SurveyUnavailableError
from app.features.respondent.repositories import sessions as repository
from app.features.respondent.schemas import CompleteSessionRequest, StartSessionRequest
from app.features.respondent.services import sessions as service
from app.features.respondent.services.identity import COOKIE_NAME
from app.features.submissions import repository as result_repository
from app.features.submissions.service import ResultService
from app.features.submissions.services.export import batch_snapshots
from app.features.surveys.services.compilation import compile_claim
from app.helpers import decode_base64url, encode_base64url
from app.integrations.kms import KMS
from app.models.orm import EncryptedResponse
from app.models.schema.shared_models import SubmissionSnapshot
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
        identity=IdentityPlan(subject_id=SubjectId(subject_id), subject_code="subject", operation=ReuseSubject(user_id=None, expected_owner=None)),
        response_store_id=ResponseStoreId(3),
        assigned_subject_id=SubjectId(subject_id) if single_use else None,
        link_id=SurveyLinkId(link_id) if link_id else None,
        single_use=single_use,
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


@pytest.fixture
def issued(monkeypatch, transaction, credential, survey_key_cache):
    kms = MemoryKMS()
    keys = SurveyKeys(kms, "test", "encryption-arn", "linkage-arn")
    rows = {}
    # Publishing compiled the version's answer definitions.
    version = SimpleNamespace(id=4, answer_definitions=credential.claim)
    link = SimpleNamespace(id=UUID(int=5), assigned_subject_id=UUID(int=6))
    subject = SimpleNamespace(id=UUID(int=6), subject_code="subject")

    async def create_session(session, access, record, recognition_hash):
        rows["record"] = record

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

    monkeypatch.setattr(repository, "mark_completed", mark_completed)
    access = SurveyAccess(SecretStr("s" * 32))
    access_token = access.issue(grant(subject.id, link.id, True, rows["key"], version.answer_definitions), None)[0]
    request = StartSessionRequest(access_token=access_token)
    session_service = service.SessionService(access, credential.issuer, ResponseRecovery(keys, "response"))
    result, _ = asyncio.run(session_service.start(transaction, None, survey_key_cache, request))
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


def test_start_copies_the_signed_definitions_without_sending_the_document(issued):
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


@pytest.mark.parametrize("caller", [None, UUID(int=9)])
def test_start_checks_account_binding_before_database_work(issued, monkeypatch, transaction, caller):
    access = grant(UUID(int=6), None, False, issued.key)
    operation = ReuseSubject(user_id=UserId(UUID(int=8)), expected_owner=None)
    bound = msgspec.structs.replace(access, identity=msgspec.structs.replace(access.identity, operation=operation))
    request = StartSessionRequest(access_token=issued.service.access.issue(bound, None)[0])
    lookup = AsyncMock()
    monkeypatch.setattr(repository, "create_session", lookup)
    with pytest.raises(SurveyAccessAccountError):
        asyncio.run(issued.service.start(transaction, caller, issued.cache, request))
    lookup.assert_not_awaited()


def signed_digest(issued) -> str:
    return issued.service.access.verify(issued.request.access_token).public_keys_digest


@pytest.mark.parametrize("cached", ["evicted", "substituted"])
def test_a_cache_miss_reads_the_signed_keys_and_caches_them_again(issued, transaction, cached):
    identifier = (issued.key.survey_id, issued.key.version)
    if cached == "evicted":
        issued.cache.delete(*identifier)
    else:
        # Another writer's bytes under the signed name: their digest differs, so they are a miss.
        attacker = asyncio.run(issued.keys.create(SurveyId(2), SurveyKeyVersionId(1)))
        issued.cache.insert(attacker.survey_id, attacker.version, attacker.protocol_version, attacker.public_key, attacker.linkage_public_key)
    asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
    issued.lookup.assert_awaited_once_with(transaction, SurveyId(2), SurveyKeyVersionId(1))
    assert issued.cache.get(issued.key.survey_id, issued.key.version, expected_digest=decode_base64url(signed_digest(issued))) == (
        issued.key.protocol_version,
        issued.key.public_key,
        issued.key.linkage_public_key,
    )
    # The session's locator opens under the signed key's SK_link.
    recovery = ResponseRecovery(issued.keys, "response")
    asyncio.run(recovery.locator(issued.record, issued.key))
    assert transaction.outcome == "committed" and issued.kms.opens == [LINKAGE_PURPOSE]


@pytest.mark.parametrize("stored,error", [("missing", SurveyUnavailableError), ("different", MalformedKeyMaterialError)])
def test_a_cache_miss_refuses_keys_other_than_the_signed_ones(issued, monkeypatch, transaction, stored, error):
    issued.cache.delete(issued.key.survey_id, issued.key.version)
    other = asyncio.run(issued.keys.create(SurveyId(2), SurveyKeyVersionId(1))) if stored == "different" else None
    create_session = AsyncMock()
    monkeypatch.setattr(repository, "get_public_keys", AsyncMock(return_value=other))
    monkeypatch.setattr(repository, "create_session", create_session)
    with pytest.raises(error):
        asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
    assert create_session.await_count == 0 and transaction.outcome == "rolled back"


def test_failed_atomic_write_rolls_back_start(issued, monkeypatch, transaction):
    write = AsyncMock(side_effect=LinkAlreadyUsedError)
    monkeypatch.setattr(repository, "create_session", write)
    with pytest.raises(LinkAlreadyUsedError):
        asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
    assert transaction.outcome == "rolled back" and write.await_count == 1


def test_full_recovery_survives_reconstructing_capabilities(issued):
    recovery = ResponseRecovery(SurveyKeys(issued.kms, "test", None, None), "response")
    locator = asyncio.run(recovery.locator(issued.record, issued.key))
    snapshot = SubmissionSnapshot(answers=())
    payload = encrypt_snapshot(snapshot, issued.record.session_public_key, issued.record.protocol_version, "response", locator, 12)
    row = EncryptedResponse(
        protocol_version=issued.record.protocol_version, response_locator=locator, revision=SnapshotRevision(12), encrypted_payload=payload
    )
    assert asyncio.run(recovery.decrypt(issued.record, issued.key, row, locator)) == SubmissionSnapshot(answers=())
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
    assert issued.verifier.verify(issued.response.submission_token)[0] == 1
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
    token = access.issue(grant(UUID(int=6), None, False), None)[0]
    response = feature_client.post("/respondent/submission-sessions", json={"access_token": token})
    assert response.status_code == 503


@pytest.mark.parametrize("failed", [False, True])
def test_start_accepts_large_access_tokens_and_only_sets_recognition_after_success(feature_client, issued, monkeypatch, failed):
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

    async def start(self, session, user_id, cache, data):
        assert issued.service.access.verify(data.access_token) == access
        if failed:
            raise LinkAlreadyUsedError
        return issued.response, "new-browser-token"

    monkeypatch.setattr(service.SessionService, "start", start)
    response = feature_client.post("/respondent/submission-sessions", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == (403 if failed else 201)
    if failed:
        assert "set-cookie" not in response.headers
    else:
        cookie = response.headers["set-cookie"]
        for attribute in (f"{COOKIE_NAME}=new-browser-token", "HttpOnly", "Secure", "SameSite=lax", "Path=/respondent", "Max-Age=31536000"):
            assert attribute in cookie
        assert "recognition" not in response.json()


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


@pytest.mark.parametrize("with_responses", [True, False])
def test_export_batch_reuses_keys_by_version_without_retaining_them(issued, monkeypatch, transaction, with_responses):
    records = [(issued.record, issued.key)]
    current = [issued.key]

    async def collect(session, access, record, recognition_hash):
        records.append((record, current[0]))

    monkeypatch.setattr(repository, "create_session", collect)
    asyncio.run(issued.service.start(transaction, None, issued.cache, issued.request))
    # A rotation: resolution now signs and caches version 2.
    current[0] = asyncio.run(issued.keys.create(SurveyId(2), SurveyKeyVersionId(2)))
    key = current[0]
    issued.cache.insert(key.survey_id, key.version, key.protocol_version, key.public_key, key.linkage_public_key)
    rotated = issued.service.access.issue(grant(issued.subject.id, None, False, current[0]), None)[0]
    asyncio.run(issued.service.start(transaction, None, issued.cache, StartSessionRequest(access_token=rotated)))
    assert records[-1][0].key_version == 2
    recovery = ResponseRecovery(issued.keys, "response")
    stored = {}
    snapshot = SubmissionSnapshot(answers=())
    if with_responses:
        for record, key in records:
            locator = asyncio.run(recovery.locator(record, key))
            stored[bytes(locator)] = EncryptedResponse(
                response_locator=locator,
                protocol_version=record.protocol_version,
                revision=SnapshotRevision(1),
                encrypted_payload=encrypt_snapshot(snapshot, record.session_public_key, record.protocol_version, "response", locator, 1),
            )
    read = AsyncMock(return_value=stored)
    monkeypatch.setattr(responses, "get_responses", read)
    batch: Any = [SimpleNamespace(SubmissionSession=record, SurveyKeyVersion=key) for record, key in records]
    # A new batch opens each version again. Nothing is cached on the shared capability.
    for _ in range(2):
        issued.kms.opens.clear()
        result = asyncio.run(batch_snapshots(AsyncMock(), recovery, batch))
        assert issued.kms.opens.count(LINKAGE_PURPOSE) == 2
        assert issued.kms.opens.count("flowform:survey-private-key") == (2 if with_responses else 0)
        assert result == ({record.id: SubmissionSnapshot(answers=()) for record, _ in records} if with_responses else {})
    assert read.await_count == 2


@pytest.mark.parametrize("invalid", ["unbound_caller", "owned_target", "self_transfer", "self_merge", "duplicate_sources"])
def test_malformed_signed_identity_plans_are_rejected(invalid):
    access = SurveyAccess(SecretStr("s" * 32))
    payload = msgspec.to_builtins(grant(UUID(int=6), None, False))
    identity = payload["identity"]
    identity["operation"] = {"action": "bind", "user_id": str(UUID(int=7))}
    if invalid == "unbound_caller":
        identity["operation"]["user_id"] = None
    elif invalid == "owned_target":
        identity["operation"]["expected_owner"] = str(UUID(int=8))
    elif invalid == "self_transfer":
        identity["operation"]["transfer_from"] = identity["subject_id"]
    elif invalid == "self_merge":
        identity["anonymous_source"] = identity["subject_id"]
    else:
        identity["operation"]["transfer_from"] = identity["anonymous_source"] = str(UUID(int=9))
    token = access.sign(payload, expires_at=2**31)
    with pytest.raises(InvalidSurveyAccessError):
        access.verify(token)


@pytest.mark.parametrize(
    "operation",
    [
        {"action": "reuse", "user_id": None, "expected_owner": None},
        {"action": "create", "user_id": str(UUID(int=7))},
        {"action": "bind", "user_id": str(UUID(int=7)), "transfer_from": str(UUID(int=8))},
    ],
)
def test_identity_operations_round_trip_through_signed_access_tokens(operation):
    access = SurveyAccess(SecretStr("s" * 32))
    payload = msgspec.to_builtins(grant(UUID(int=6), None, False))
    payload["identity"].update(operation=operation, recognition={"revoke_token_hash": "old"})
    token = access.sign(payload, expires_at=2**31)
    verified = access.verify(token)
    assert msgspec.to_builtins(verified.identity) == payload["identity"]
    assert verified.user_id == (UUID(operation["user_id"]) if operation["user_id"] else None)


@pytest.mark.parametrize("invalid", ["unknown_action", "missing_action", "legacy_flags", "legacy_merge"])
def test_identity_actions_reject_invalid_or_legacy_operation_fields(invalid):
    access = SurveyAccess(SecretStr("s" * 32))
    payload = msgspec.to_builtins(grant(UUID(int=6), None, False))
    if invalid == "unknown_action":
        payload["identity"]["operation"]["action"] = "merge"
    elif invalid == "missing_action":
        del payload["identity"]["operation"]["action"]
    elif invalid == "legacy_flags":
        payload["identity"].update(subject_user_id=None, create=True, bind=True)
    else:
        payload["identity"].update(merge=[], rotate_recognition=True)
    token = access.sign(payload, expires_at=2**31)
    with pytest.raises(InvalidSurveyAccessError):
        access.verify(token)
