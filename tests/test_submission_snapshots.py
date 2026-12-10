"""Real credential/crypto boundaries with fake persistence; no database startup."""

import asyncio
import base64
import json
from compression import zstd
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from uuid import UUID

import cbor2
import jwt
import msgspec
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.encryption import claims as claims_module
from app.capabilities.encryption.claims import DefinitionsTooLargeError, decode_definitions, encode_definitions
from app.capabilities.encryption.errors import InvalidSubmissionCredential
from app.capabilities.encryption.keys import HybridPrivateKey, load_public_key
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
from app.features.respondent.errors import InvalidSnapshotError, StaleSnapshotError
from app.features.respondent.schemas import SavedSnapshotResponse, SaveSnapshotRequest
from app.features.respondent.services.snapshots import SnapshotService, validate_snapshot
from app.features.surveys.services.compilation import compile_claim, compile_field
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.answers import IntegerAnswer
from app.models.schema.survey_document.definitions import (
    BooleanDefinition,
    ChoiceDefinition,
    ChoiceSetDefinition,
    DateDefinition,
    IntegerDefinition,
    MatchingDefinition,
    NumberDefinition,
    StringDefinition,
)
from app.models.schema.survey_document.types import ChoiceOptionKey, MatchingMatchKey, MatchingPromptKey, SurveyFieldKey
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision
from app.repositories import responses as repository

FIELD = SurveyFieldKey(21)
OPTION = ChoiceOptionKey(22)
PROFILE = ProtocolVersion(1)
LOCATOR = b"L" * 32
SNAPSHOT = msgspec.json.Decoder(SubmissionSnapshot)
REQUEST = msgspec.json.Decoder(SaveSnapshotRequest)


def body(token, revision="1", value=5) -> dict:
    return {
        "submission_token": token,
        "revision": revision,
        "answers": [{"type": "integer", "field_key": FIELD, "state": "answered", "answer_value": value}],
    }


def request(token, revision="1", value=5) -> SaveSnapshotRequest:
    return REQUEST.decode(json.dumps(body(token, revision, value)))


def snapshot(*answers: dict) -> SubmissionSnapshot:
    return SNAPSHOT.decode(json.dumps({"answers": list(answers)}))


def resign(credential, claims: dict, key=None, headers=None) -> str:
    return jwt.encode(
        claims, key or credential.issuer.private_key, algorithm="EdDSA", headers=headers or {"typ": "flowform-submission+jwt", "kid": "test"}
    )


def signed_claims(credential) -> dict:
    return jwt.decode(credential.token, credential.issuer.require_enabled().public_key(), algorithms=["EdDSA"], audience="test:snapshot")


def frame(raw: bytes) -> str:
    return base64.urlsafe_b64encode(zstd.compress(raw)).rstrip(b"=").decode()


# Credentials


def test_credential_contains_authority_without_core_identity(credential):
    protocol, namespace, public_key, locator, definitions = credential.verifier.verify(credential.token)
    assert protocol == PROFILE and namespace == "response"
    assert public_key == credential.recipient.public_bytes() and locator == LOCATOR
    assert definitions == credential.definitions
    claims = signed_claims(credential)
    assert claims["answer_definitions"] == credential.claim
    assert set(claims).isdisjoint({"sub", "session_id", "user_id", "survey_id", "project_id"})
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
        {"answer_definitions": ""},
        {"answer_definitions": "not+base64url"},
        {"answer_definitions": frame(b'[{"type":"boolean","field_key":1}]')},
        {"answer_definitions": frame(b'[["boolean",1]]') + "A"},
        {"answer_definitions": [["boolean", 1]]},
    ],
)
def test_signed_but_invalid_authority_is_rejected(credential, change):
    token = resign(credential, signed_claims(credential) | change)
    with pytest.raises(InvalidSubmissionCredential):
        credential.verifier.verify(token)


@pytest.mark.parametrize(
    "headers",
    [
        {"typ": "JWT", "kid": "test"},
        {"typ": "flowform-submission+jwt", "kid": "unknown"},
    ],
)
def test_wrong_header_profiles_are_rejected(credential, headers):
    with pytest.raises(InvalidSubmissionCredential):
        credential.verifier.verify(resign(credential, signed_claims(credential), headers=headers))


def test_wrong_signature_is_rejected(credential):
    with pytest.raises(InvalidSubmissionCredential):
        credential.verifier.verify(resign(credential, signed_claims(credential), key=Ed25519PrivateKey.generate()))


# Compiled definitions


def test_the_positional_definition_encoding_is_pinned():
    """Profile 1 fixes each type's field order; reordering a struct must fail here."""
    definitions = (
        StringDefinition(field_key=SurveyFieldKey(1), max=500),
        IntegerDefinition(field_key=SurveyFieldKey(2), min=0, max=10),
        NumberDefinition(field_key=SurveyFieldKey(3), min=-1.5),
        BooleanDefinition(field_key=SurveyFieldKey(4)),
        DateDefinition(field_key=SurveyFieldKey(5), min=date(2026, 1, 1), max=date(2026, 12, 31)),
        ChoiceDefinition(field_key=SurveyFieldKey(6), allowed_options=frozenset({ChoiceOptionKey(0)})),
        ChoiceSetDefinition(field_key=SurveyFieldKey(7), allowed_options=frozenset({ChoiceOptionKey(1)}), min=1, max=2),
        MatchingDefinition(
            field_key=SurveyFieldKey(8),
            allowed_prompts=frozenset({MatchingPromptKey(2)}),
            allowed_matches=frozenset({MatchingMatchKey(3)}),
            min=1,
            max=4,
            distinct_matches=True,
        ),
    )
    assert msgspec.json.encode(definitions) == (
        b'[["string",1,null,500],["integer",2,0,10],["number",3,-1.5,null],["boolean",4],'
        b'["date",5,"2026-01-01","2026-12-31"],["choice",6,[0]],["choice_set",7,[1],1,2],'
        b'["matching",8,[2],[3],1,4,true]]'
    )
    assert decode_definitions(encode_definitions(definitions)) == definitions


@pytest.mark.parametrize(
    "raw",
    [
        b'[["matching",21]]',
        b'[["matching",21,[],[],null,null,false,1]]',
        b'[["choice",21]]',
        b'[["integer",21,[]]]',
        b'[["text",21]]',
    ],
)
def test_definitions_decode_only_their_own_positions(raw):
    with pytest.raises(ValueError):
        decode_definitions(frame(raw))


def test_oversized_definitions_are_refused_when_encoded(monkeypatch):
    definitions = (BooleanDefinition(field_key=FIELD),)
    claim = encode_definitions(definitions)
    monkeypatch.setattr(claims_module, "MAX_DEFINITIONS_CLAIM", len(claim) - 1)
    with pytest.raises(DefinitionsTooLargeError):
        encode_definitions(definitions)


def test_a_decompression_bomb_is_refused_without_inflating_it():
    bomb = frame(b"[" + b" " * (claims_module.MAX_DEFINITIONS_BYTES + 1) + b"]")
    assert len(bomb) < 1_000
    with pytest.raises(ValueError, match="one complete frame within the limit"):
        decode_definitions(bomb)


# Saving


@pytest.mark.parametrize("revision", ["0", "-1", "01", "1.1", "9223372036854775808", 1, True])
def test_revision_transport_is_exact_and_bounded(credential, revision):
    with pytest.raises(msgspec.ValidationError):
        request(credential.token, revision)


def test_clear_and_omission_are_complete_replacements(credential):
    for given in (snapshot(), snapshot({"type": "cleared", "field_key": FIELD, "state": "cleared"})):
        validate_snapshot(given, credential.definitions)
        payload = encrypt_snapshot(given, credential.recipient.public_bytes(), PROFILE, "response", LOCATOR, 100)
        assert decrypt_snapshot(payload, credential.recipient, PROFILE, "response", LOCATOR, 100) == given


@pytest.mark.parametrize("namespace,locator,revision", [("other", LOCATOR, 1), ("response", b"X" * 32, 1), ("response", LOCATOR, 2)])
def test_snapshot_authenticates_namespace_locator_and_revision(credential, namespace, locator, revision):
    given = SubmissionSnapshot(answers=request(credential.token).answers)
    payload = encrypt_snapshot(given, credential.recipient.public_bytes(), PROFILE, "response", LOCATOR, 1)
    with pytest.raises(InvalidTag):
        decrypt_snapshot(payload, credential.recipient, PROFILE, namespace, locator, revision)


def test_snapshot_plaintext_is_sorted_by_field_key():
    answers = [{"type": "boolean", "field_key": key, "state": "answered", "answer_value": True} for key in (300, 2, 41)]
    assert encode_snapshot(snapshot(*answers)) == encode_snapshot(snapshot(*sorted(answers, key=lambda answer: answer["field_key"])))


def test_choice_membership_duplicates_and_answer_identity_are_checked():
    definitions = (ChoiceSetDefinition(field_key=FIELD, allowed_options=frozenset({OPTION})),)
    with pytest.raises(ValueError):
        validate_snapshot(snapshot({"type": "choice_set", "field_key": FIELD, "state": "answered", "answer_value": [99]}), definitions)
    with pytest.raises(msgspec.ValidationError):
        snapshot({"type": "choice_set", "field_key": FIELD, "state": "answered", "answer_value": [OPTION, OPTION]})
    cleared = {"type": "cleared", "field_key": FIELD, "state": "cleared"}
    with pytest.raises(ValueError):
        validate_snapshot(snapshot(cleared, cleared), definitions)
    with pytest.raises(ValueError):
        validate_snapshot(snapshot(cleared | {"field_key": 999}), definitions)


def test_saved_values_cannot_supply_weaker_constraints(credential):
    data = body(credential.token)
    data["answers"][0]["answer_spec"] = {"type": "integer", "required": False}
    with pytest.raises(msgspec.ValidationError):
        REQUEST.decode(json.dumps(data))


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
    restored = decrypt_snapshot(stored["payload"], credential.recipient, PROFILE, "response", LOCATOR, 12)
    assert isinstance(restored.answers[0], IntegerAnswer)
    assert restored.answers[0].state == "answered" and restored.answers[0].answer_value == 5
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
    response = feature_client.put("/respondent/submission-sessions/current/snapshot", json=body("credential"))
    assert response.status_code == 200 and response.json() == {"revision": "1"}
    assert "no-store" in response.headers["cache-control"]


@pytest.mark.parametrize(
    "data",
    [
        {"revision": "1", "answers": []},
        body("credential") | {"answers": [{"field_key": FIELD, "state": "answered", "answer_value": 5}]},
        body("credential") | {"revision": "01"},
    ],
)
def test_http_refuses_malformed_save_requests(feature_client, data):
    response = feature_client.put("/respondent/submission-sessions/current/snapshot", json=data)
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
        json=body(credential.token),
        headers={"Authorization": "an-invalid-auth0-header"},
    )
    assert response.status_code == 200 and len(calls) == 1
    locator, revision, payload = calls[0]
    restored = decrypt_snapshot(payload, credential.recipient, PROFILE, "response", locator, revision)
    assert restored == snapshot(*body(credential.token)["answers"])


def test_real_http_save_rejects_a_bad_signature_before_writing(feature_client, monkeypatch, credential):
    snapshot_service = feature_client.app.dependencies["snapshot_service"].dependency()
    snapshot_service.verifier = credential.verifier

    async def unexpected(*args):
        pytest.fail("bad signature reached the database")

    monkeypatch.setattr(repository, "save_snapshot", unexpected)
    other = resign(credential, signed_claims(credential), key=Ed25519PrivateKey.generate())
    response = feature_client.put("/respondent/submission-sessions/current/snapshot", json=body(other))
    assert response.status_code == 401


# Documents and compilation


def one_field(field: dict) -> dict:
    return {"title": "Survey", "sections": [{"id": "s", "title": "S", "blocks": [{"type": "input", "id": "b", "field": field}]}]}


def test_a_document_refuses_a_field_whose_interaction_cannot_collect_its_answer_spec():
    field = {"key": FIELD, "id": "f", "prompt": "Number?", "interaction": {"kind": "number"}, "answerSpec": {"type": "string", "required": False}}
    with pytest.raises(ValidationError, match="field interaction and answer specification disagree"):
        SurveyContent.model_validate(one_field(field))


def matching_content(interaction: dict, answer_spec: dict) -> SurveyContent:
    return SurveyContent.model_validate(
        one_field({"key": FIELD, "id": "f", "prompt": "Match?", "interaction": interaction, "answerSpec": answer_spec})
    )


def test_compiler_carries_matching_prompts_and_matches_and_drops_requiredness():
    prompt = {"key": 7, "id": "p", "label": "Prompt"}
    match = {"key": OPTION, "id": "m", "label": "Match"}
    interaction = {"kind": "matching", "prompts": [prompt], "matches": [match]}
    (definition,) = decode_definitions(
        compile_claim(matching_content(interaction, {"type": "matching", "required": True, "max": 1, "distinctMatches": True}))
    )
    assert definition == MatchingDefinition(
        field_key=FIELD,
        allowed_prompts=frozenset({MatchingPromptKey(7)}),
        allowed_matches=frozenset({MatchingMatchKey(OPTION)}),
        max=1,
        distinct_matches=True,
    )
    for repeated in (interaction | {"prompts": [prompt, prompt]}, interaction | {"matches": [match, match]}):
        with pytest.raises(ValidationError, match="duplicate matching keys"):
            matching_content(repeated, {"type": "matching", "required": True})
    for bad_interaction, spec in [
        (interaction, {"type": "choice_set", "required": True}),
        ({"kind": "multiple_choice", "options": [match]}, {"type": "matching", "required": True}),
    ]:
        with pytest.raises(ValidationError, match="field interaction and answer specification disagree"):
            matching_content(bad_interaction, spec)


def test_a_document_refuses_repeated_options():
    option = {"key": OPTION, "id": "o", "label": "Option"}
    field = {"key": FIELD, "id": "f", "prompt": "Pick?", "interaction": {"kind": "single_choice", "options": [option, option]}}
    with pytest.raises(ValidationError, match="duplicate option keys"):
        SurveyContent.model_validate(one_field(field | {"answerSpec": {"type": "choice", "required": True}}))


def test_a_document_refuses_repeated_field_keys():
    field = {"key": FIELD, "id": "f", "prompt": "Name?", "interaction": {"kind": "short_text"}, "answerSpec": {"type": "string", "required": False}}
    blocks = [{"type": "input", "id": f"b{index}", "field": field | {"id": f"f{index}"}} for index in range(2)]
    with pytest.raises(ValidationError, match="duplicate field keys"):
        SurveyContent.model_validate({"title": "Survey", "sections": [{"id": "s", "title": "S", "blocks": blocks}]})


def test_a_compiled_claim_decodes_to_the_compiled_definitions():
    option = {"key": OPTION, "id": "o", "label": "Option"}
    content = SurveyContent.model_validate(
        one_field(
            {
                "key": FIELD,
                "id": "f",
                "prompt": "Pick?",
                "interaction": {"kind": "single_choice", "options": [option]},
                "answerSpec": {"type": "choice", "required": True},
            }
        )
    )
    assert decode_definitions(compile_claim(content)) == tuple(compile_field(field) for field in content.input_fields())


# Profile fixture and persistence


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
    assert restored == msgspec.convert(fixture["snapshot"], SubmissionSnapshot)
    assert encode_snapshot(restored) == binary("snapshot_plaintext")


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


def test_recovery_restores_all_canonical_answer_variants(credential):
    given = snapshot(
        {"type": "string", "field_key": 1, "state": "answered", "answer_value": "Text"},
        {"type": "integer", "field_key": 2, "state": "answered", "answer_value": 7},
        {"type": "number", "field_key": 3, "state": "answered", "answer_value": 2.5},
        {"type": "boolean", "field_key": 4, "state": "answered", "answer_value": True},
        {"type": "date", "field_key": 5, "state": "answered", "answer_value": "2026-12-11"},
        {"type": "choice", "field_key": 6, "state": "answered", "answer_value": 0},
        {"type": "choice_set", "field_key": 7, "state": "answered", "answer_value": [0, 1]},
        {"type": "matching", "field_key": 8, "state": "answered", "answer_value": {"pairs": [{"prompt_key": 0, "match_key": 1}]}},
        {"type": "cleared", "field_key": 9, "state": "cleared"},
    )
    payload = encrypt_snapshot(given, credential.recipient.public_bytes(), PROFILE, "response", LOCATOR, 1)
    restored = decrypt_snapshot(payload, credential.recipient, PROFILE, "response", LOCATOR, 1)
    assert isinstance(restored, SubmissionSnapshot)
    assert restored == given
    assert encode_snapshot(restored) == encode_snapshot(given)
    assert json.loads(msgspec.json.encode(restored)) == json.loads(msgspec.json.encode(given))


@pytest.mark.parametrize(
    "decoded",
    [
        {"answers": [], "unexpected": True},
        {"answers": [{"type": "date", "field_key": 1, "state": "answered", "answer_value": "invalid"}]},
        {"answers": [{"type": "choice_set", "field_key": 1, "state": "answered", "answer_value": [0, 0]}]},
    ],
)
def test_recovery_rejects_authenticated_plaintext_that_is_not_a_snapshot(credential, decoded):
    payload = suite(PROFILE).encrypt(
        cbor2.dumps(decoded, canonical=True),
        load_public_key(credential.recipient.public_bytes()),
        info=context("submission-snapshot", PROFILE, "response", LOCATOR, 1),
    )
    with pytest.raises(ValueError):
        decrypt_snapshot(payload, credential.recipient, PROFILE, "response", LOCATOR, 1)
