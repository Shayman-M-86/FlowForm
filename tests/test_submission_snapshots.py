"""Real credential/crypto boundaries with fake persistence; no database startup."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import jwt
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.encryption.keys import HybridPrivateKey
from app.capabilities.encryption.snapshots import (
    context,
    decrypt_snapshot,
    encode_snapshot,
    encrypt_snapshot,
    key_context,
    locator_context,
    open_locator,
    suite,
)
from app.capabilities.encryption.tokens import InvalidSubmissionCredential, decode_binary
from app.features.respondent.errors import InvalidSnapshotError, StaleSnapshotError
from app.features.respondent.schemas import SavedSnapshotResponse, SaveSnapshotRequest
from app.features.respondent.services.snapshots import SnapshotService
from app.models.schema.survey_document import AnswerDefinition, SurveyContent
from app.models.schema.survey_document.validation.compile import compile_definitions
from app.models.schema.survey_document.validation.definitions import ChoiceDefinition, MatchingDefinition
from app.models.schema.survey_document.validation.submissions import SubmissionSnapshot
from app.models.schema.survey_document.validation.validator import validate_snapshot
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision
from app.repositories import responses as repository

FIELD = UUID(int=21)
OPTION = UUID(int=22)
PROFILE = ProtocolVersion(1)
LOCATOR = b"L" * 32


def request(token, revision="1", value=5):
    return SaveSnapshotRequest(
        submission_token=token, revision=revision, answers=[{"field_uuid": str(FIELD), "state": "answered", "answer_value": value}]
    )


def test_credential_contains_authority_without_core_identity(credential):
    claims = credential.verifier.verify(credential.token)
    assert claims.answer_definitions == credential.definitions
    assert decode_binary(claims.response_locator, 32) == LOCATOR
    assert set(claims.model_dump()).isdisjoint({"sub", "session_id", "user_id", "survey_id", "project_id"})
    assert not hasattr(credential.verifier, "private_key")


@pytest.mark.parametrize(
    "change",
    [
        {"purpose": "permission"},
        {"aud": "other"},
        {"iss": "other"},
        {"protocol_version": 2},
        {"store_namespace": "unconfigured"},
        {"response_locator": "bad"},
        {"session_public_key": "bad"},
        {"exp": 1},
        {"iat": 1, "nbf": 1},
    ],
)
def test_signed_but_invalid_authority_is_rejected(credential, change):
    claims = credential.verifier.verify(credential.token).model_dump(mode="json") | change
    token = jwt.encode(claims, credential.issuer.private_key, algorithm="EdDSA", headers={"typ": "flowform-submission+jwt", "kid": "test"})
    with pytest.raises(InvalidSubmissionCredential):
        credential.verifier.verify(token)


@pytest.mark.parametrize(
    "headers",
    [
        {"typ": "JWT", "kid": "test"},
        {"typ": "flowform-submission+jwt", "kid": "unknown"},
        {"typ": "flowform-submission+jwt", "kid": "test", "jku": "https://untrusted.test"},
    ],
)
def test_wrong_header_profiles_are_rejected(credential, headers):
    token = jwt.encode(
        credential.verifier.verify(credential.token).model_dump(mode="json"), credential.issuer.private_key, algorithm="EdDSA", headers=headers
    )
    with pytest.raises(InvalidSubmissionCredential):
        credential.verifier.verify(token)


def test_wrong_signature_is_rejected(credential):
    token = jwt.encode(
        credential.verifier.verify(credential.token).model_dump(mode="json"),
        Ed25519PrivateKey.generate(),
        algorithm="EdDSA",
        headers={"typ": "flowform-submission+jwt", "kid": "test"},
    )
    with pytest.raises(InvalidSubmissionCredential):
        credential.verifier.verify(token)


@pytest.mark.parametrize("revision", ["0", "-1", "01", "1.1", "9223372036854775808", 1, True])
def test_revision_transport_is_exact_and_bounded(credential, revision):
    with pytest.raises(ValidationError):
        request(credential.token, revision)


def test_clear_and_omission_are_complete_replacements(credential):
    for answers in ([], [{"field_uuid": str(FIELD), "state": "cleared"}]):
        snapshot = SubmissionSnapshot(answers=answers)
        validate_snapshot(snapshot, credential.definitions)
        payload = encrypt_snapshot(snapshot, credential.recipient.public_bytes(), PROFILE, "response", LOCATOR, 100)
        assert decrypt_snapshot(payload, credential.recipient, PROFILE, "response", LOCATOR, 100) == snapshot.model_dump(mode="json")


@pytest.mark.parametrize("namespace,locator,revision", [("other", LOCATOR, 1), ("response", b"X" * 32, 1), ("response", LOCATOR, 2)])
def test_snapshot_authenticates_namespace_locator_and_revision(credential, namespace, locator, revision):
    snapshot = SubmissionSnapshot(answers=request(credential.token).answers)
    payload = encrypt_snapshot(snapshot, credential.recipient.public_bytes(), PROFILE, "response", LOCATOR, 1)
    with pytest.raises(InvalidTag):
        decrypt_snapshot(payload, credential.recipient, PROFILE, namespace, locator, revision)


def test_choice_membership_duplicates_and_answer_identity_are_checked():
    definitions = (
        ChoiceDefinition.model_validate({"field_uuid": FIELD, "answer_spec": {"type": "choice_set", "required": False}, "allowed_options": [OPTION]}),
    )
    for value in ([str(UUID(int=99))], [str(OPTION), str(OPTION)]):
        snapshot = SubmissionSnapshot(answers=[{"field_uuid": str(FIELD), "state": "answered", "answer_value": value}])
        with pytest.raises(ValueError):
            validate_snapshot(snapshot, definitions)
    with pytest.raises(ValueError):
        validate_snapshot(SubmissionSnapshot(answers=[{"field_uuid": str(FIELD), "state": "cleared"}] * 2), definitions)
    with pytest.raises(ValueError):
        validate_snapshot(SubmissionSnapshot(answers=[{"field_uuid": str(UUID(int=999)), "state": "cleared"}]), definitions)


def test_saved_values_cannot_supply_weaker_constraints(credential):
    data = request(credential.token).model_dump(mode="json")
    data["answers"][0]["answer_spec"] = {"type": "integer", "required": False}
    with pytest.raises(ValidationError):
        SaveSnapshotRequest.model_validate(data)


def test_conditional_service_accepts_gaps_and_never_replaces_newer_data(monkeypatch, transaction, credential):
    stored = {}
    calls = []

    async def upsert(session, locator, protocol, revision, payload):
        calls.append(revision)
        if stored and revision <= stored["revision"]:
            return None
        stored.update(revision=revision, payload=payload)
        return revision

    monkeypatch.setattr(repository, "save_snapshot", upsert)
    service = SnapshotService(credential.verifier)
    assert asyncio.run(service.save(transaction, request(credential.token, "12"))).revision == "12"
    for old in ("12", "10", "11"):
        with pytest.raises(StaleSnapshotError):
            asyncio.run(service.save(transaction, request(credential.token, old, 8)))
    snapshot = decrypt_snapshot(stored["payload"], credential.recipient, PROFILE, "response", LOCATOR, 12)
    answer = snapshot["answers"][0]
    assert answer["state"] == "answered" and answer.get("answer_value") == 5
    assert calls == [12, 12, 10, 11]


def test_invalid_answers_never_reach_persistence(monkeypatch, transaction, credential):
    async def unexpected(*args):
        pytest.fail("invalid input reached the response database")

    monkeypatch.setattr(repository, "save_snapshot", unexpected)
    with pytest.raises(InvalidSnapshotError):
        asyncio.run(SnapshotService(credential.verifier).save(transaction, request(credential.token, value=11)))


def test_http_snapshot_uses_its_credential_without_auth0(feature_client, monkeypatch):
    async def save(self, session, data):
        return SavedSnapshotResponse(revision=data.revision)

    monkeypatch.setattr(SnapshotService, "save", save)
    response = feature_client.put("/respondent/submission-sessions/current/snapshot", json=request("credential").model_dump(mode="json"))
    assert response.status_code == 200 and response.json() == {"revision": "1"}
    assert "no-store" in response.headers["cache-control"]


def test_http_does_not_accept_missing_save_authority(feature_client):
    response = feature_client.put("/respondent/submission-sessions/current/snapshot", json={"revision": "1", "answers": []})
    assert response.status_code == 400


def test_real_http_save_verifies_jwt_and_ignores_auth0_header(feature_client, monkeypatch, credential):
    snapshot_service = feature_client.app.dependencies["snapshot_service"].dependency()
    snapshot_service.verifier = credential.verifier
    calls = []

    async def upsert(session, locator, protocol, revision, payload):
        calls.append((locator, revision, payload))
        return revision

    monkeypatch.setattr(repository, "save_snapshot", upsert)
    response = feature_client.put(
        "/respondent/submission-sessions/current/snapshot",
        json=request(credential.token).model_dump(mode="json"),
        headers={"Authorization": "an-invalid-auth0-header"},
    )
    assert response.status_code == 200 and len(calls) == 1
    locator, revision, payload = calls[0]
    restored = decrypt_snapshot(payload, credential.recipient, PROFILE, "response", locator, revision)
    assert restored == SubmissionSnapshot(answers=request(credential.token).answers).model_dump(mode="json")


def test_real_http_save_rejects_a_bad_signature_before_writing(feature_client, monkeypatch, credential):
    snapshot_service = feature_client.app.dependencies["snapshot_service"].dependency()
    snapshot_service.verifier = credential.verifier

    async def unexpected(*args):
        pytest.fail("bad signature reached the database")

    monkeypatch.setattr(repository, "save_snapshot", unexpected)
    other = jwt.encode(
        credential.verifier.verify(credential.token).model_dump(mode="json"),
        Ed25519PrivateKey.generate(),
        algorithm="EdDSA",
        headers={"typ": "flowform-submission+jwt", "kid": "test"},
    )
    response = feature_client.put("/respondent/submission-sessions/current/snapshot", json=request(other).model_dump(mode="json"))
    assert response.status_code == 401


def test_a_document_refuses_a_field_whose_interaction_cannot_collect_its_answer_spec():
    content = {
        "title": "Survey",
        "sections": [
            {
                "id": "s",
                "title": "Section",
                "blocks": [
                    {
                        "type": "input",
                        "id": "b",
                        "field": {
                            "uuid": str(FIELD),
                            "id": "f",
                            "prompt": "Number?",
                            "interaction": {"kind": "number"},
                            "answerSpec": {"type": "string", "required": False},
                        },
                    }
                ],
            }
        ],
    }
    with pytest.raises(ValidationError, match="field interaction and answer specification disagree"):
        SurveyContent.model_validate(content)


@pytest.mark.parametrize(
    "raw",
    [
        {"answer_spec": {"type": "matching", "required": True}},
        {"answer_spec": {"type": "matching", "required": True}, "allowed_options": []},
        {"answer_spec": {"type": "choice", "required": True}},
        {"answer_spec": {"type": "choice", "required": True}, "allowed_prompts": [], "allowed_matches": []},
        {"answer_spec": {"type": "integer", "required": True}, "allowed_options": []},
    ],
)
def test_definitions_carry_options_only_for_choices_and_items_only_for_matching(raw):
    with pytest.raises(ValidationError):
        TypeAdapter(AnswerDefinition).validate_python({"field_uuid": str(FIELD)} | raw)


def matching_content(interaction: dict, answer_spec: dict) -> SurveyContent:
    field = {"uuid": str(FIELD), "id": "f", "prompt": "Match?", "interaction": interaction, "answerSpec": answer_spec}
    block = {"type": "input", "id": "b", "field": field}
    return SurveyContent.model_validate({"title": "Survey", "sections": [{"id": "s", "title": "S", "blocks": [block]}]})


def test_compiler_carries_matching_prompts_and_matches():
    prompt = {"uuid": str(UUID(int=7)), "id": "p", "label": "Prompt"}
    match = {"uuid": str(OPTION), "id": "m", "label": "Match"}
    interaction = {"kind": "matching", "prompts": [prompt], "matches": [match]}
    (definition,) = compile_definitions(matching_content(interaction, {"type": "matching", "required": True}))
    assert definition == MatchingDefinition.model_validate(
        {"field_uuid": FIELD, "answer_spec": {"type": "matching", "required": True}, "allowed_prompts": [UUID(int=7)], "allowed_matches": [OPTION]}
    )
    for repeated in (interaction | {"prompts": [prompt, prompt]}, interaction | {"matches": [match, match]}):
        with pytest.raises(ValueError, match="duplicate matching identities"):
            compile_definitions(matching_content(repeated, {"type": "matching", "required": True}))
    for bad_interaction, spec in [
        (interaction, {"type": "choice_set", "required": True}),
        ({"kind": "multiple_choice", "options": [match]}, {"type": "matching", "required": True}),
    ]:
        with pytest.raises(ValidationError, match="field interaction and answer specification disagree"):
            matching_content(bad_interaction, spec)


def test_compiler_refuses_repeated_options():
    option = {"uuid": str(OPTION), "id": "o", "label": "Option"}
    field = {"uuid": str(FIELD), "id": "f", "prompt": "Pick?", "interaction": {"kind": "single_choice", "options": [option, option]}}
    content = {
        "title": "Survey",
        "sections": [
            {"id": "s", "title": "S", "blocks": [{"type": "input", "id": "b", "field": field | {"answerSpec": {"type": "choice", "required": True}}}]}
        ],
    }
    with pytest.raises(ValueError, match="duplicate option identities"):
        compile_definitions(SurveyContent.model_validate(content))


def test_a_document_refuses_repeated_field_identities():
    field = {
        "uuid": str(FIELD),
        "id": "f",
        "prompt": "Name?",
        "interaction": {"kind": "short_text"},
        "answerSpec": {"type": "string", "required": False},
    }
    blocks = [{"type": "input", "id": f"b{index}", "field": field | {"id": f"f{index}"}} for index in range(2)]
    with pytest.raises(ValidationError, match="duplicate field identities"):
        SurveyContent.model_validate({"title": "Survey", "sections": [{"id": "s", "title": "S", "blocks": blocks}]})


def test_frozen_profile_fixture_recovers_with_exact_context_bytes():
    fixture = json.loads((Path(__file__).parent / "fixtures/submission_profile_v1.json").read_text())

    def binary(name):
        return bytes.fromhex(fixture[name])

    session_id = UUID(fixture["session_id"])
    private_info = key_context("fixture", 2, session_id, 1, PROFILE, binary("session_public_key"))
    locator_info = locator_context("fixture", 2, session_id, 1, PROFILE)
    assert private_info == binary("session_key_info")
    assert locator_info == binary("locator_info")
    survey = HybridPrivateKey.from_private_bytes(binary("survey_private_key"))
    raw = suite(PROFILE).decrypt(binary("protected_session_private_key"), survey.hpke_private_key(), info=private_info)
    private = HybridPrivateKey.from_private_bytes(raw)
    locator = open_locator(binary("protected_response_locator"), binary("linkage_key"), locator_info)
    assert locator == binary("response_locator")
    assert context("submission-snapshot", PROFILE, "response", locator, 12) == binary("snapshot_info")
    restored = decrypt_snapshot(binary("encrypted_snapshot"), private, PROFILE, "response", locator, 12)
    assert restored == fixture["snapshot"]
    assert encode_snapshot(SubmissionSnapshot.model_validate(restored)) == binary("snapshot_plaintext")


def test_postgresql_write_compares_and_returns_revision_without_a_read():
    statements = []

    async def scalar(statement):
        statements.append(str(statement.compile(dialect=postgresql.dialect())))
        return 12

    session = SimpleNamespace(scalar=scalar)
    assert (
        asyncio.run(repository.save_snapshot(cast(AsyncSession, session), ResponseLocator(LOCATOR), PROFILE, SnapshotRevision(12), b"encrypted"))
        == 12
    )
    assert len(statements) == 1
    sql = statements[0]
    assert "ON CONFLICT (response_locator) DO UPDATE" in sql
    assert "excluded.revision > encrypted_responses.revision" in sql
    assert "RETURNING encrypted_responses.revision" in sql
    assert "SELECT" not in sql
