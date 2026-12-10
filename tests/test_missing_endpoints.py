"""Migration coverage: permissions, exports, provider failures and ordered erasure."""

import asyncio
import csv
import io
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import msgspec
import pytest
from litestar.testing import TestClient
from openai import APIConnectionError, AsyncOpenAI
from sqlalchemy.dialects import postgresql

from app.core.app import create_app
from app.features.respondent.repositories import resolution as public_repository
from app.features.submissions import repository as result_repository
from app.features.submissions.errors import ResponseNotFoundError
from app.features.submissions.schemas import ExportResultsRequest, ResultsExport, SubmissionSessionSummary
from app.features.submissions.service import ResultService
from app.features.submissions.services.export import answer_rows, format_export
from app.features.surveys.errors import SurveyGenerationFailedError, SurveyGenerationUnavailableError
from app.features.surveys.services.ai_import import AIImportService
from app.models.schema.limits import MAX_REVISION
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.types import SurveyFieldKey
from app.models.schema.types import (
    ProjectId,
    ProtocolVersion,
    ResponseLocator,
    SubjectId,
    SubmissionSessionId,
    SurveyId,
    SurveyVersionId,
)
from app.repositories import responses
from tests.settings_values import make_settings

ACTOR = str(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
BASE = "/projects/1/surveys/5/submissions"
FIELD = SurveyFieldKey(21)
CONTENT = {
    "title": "Feedback",
    "sections": [
        {
            "id": "main",
            "title": "Main",
            "blocks": [
                {
                    "id": "name",
                    "type": "input",
                    "field": {
                        "id": "name",
                        "key": FIELD,
                        "prompt": "Your feedback?",
                        "interaction": {"kind": "short_text"},
                        "answerSpec": {"type": "string", "required": False},
                    },
                }
            ],
        }
    ],
}


def session_record():
    """A stored submission session, as export reads it."""
    return SimpleNamespace(
        id=SubmissionSessionId(UUID(int=7)),
        survey_version_id=SurveyVersionId(2),
        project_subject_id=SubjectId(UUID(int=8)),
        link_id=None,
        session_status="in_progress",
        started_at=datetime.now(UTC),
        completed_at=None,
        completion_revision=None,
        expires_at=datetime.now(UTC),
    )


def session_read():
    return SubmissionSessionSummary(
        id=SubmissionSessionId(UUID(int=7)),
        version_number=2,
        subject_id=SubjectId(UUID(int=8)),
        link_id=None,
        status="in_progress",
        started_at=datetime.now(UTC),
        completed_at=None,
        completion_revision=None,
        expires_at=datetime.now(UTC),
    )


@pytest.mark.parametrize("format", ["csv", "json"])
def test_export_route_download(feature_client, monkeypatch, granted, format):
    granted.add("submission:view")
    export = AsyncMock(
        return_value=ResultsExport(
            "[]" if format == "json" else "session_id\r\n", f"application/{format}" if format == "json" else "text/csv", f"results.{format}"
        )
    )
    monkeypatch.setattr(ResultService, "export", export)
    result = feature_client.post(BASE + "/export", headers=HEADERS, json={"format": format, "session_ids": []})
    assert result.status_code == 200
    assert "attachment" in result.headers["content-disposition"]
    assert result.headers["cache-control"] == "no-store"
    if format == "json":
        assert result.json() == []
    assert export.call_args.args[2:4] == (1, 5)
    assert export.call_args.args[4].session_ids == []


@pytest.mark.parametrize("method,path,body", [("POST", BASE + "/export", {}), ("DELETE", BASE + f"/{UUID(int=7)}", None)])
@pytest.mark.parametrize("authorized,expected", [(False, 401), (True, 403)])
def test_results_require_permission(feature_client, granted, method, path, body, authorized, expected):
    result = feature_client.request(method, path, json=body, headers=HEADERS if authorized else {})
    assert result.status_code == expected


def test_delete_route(feature_client, monkeypatch, granted):
    granted.add("submission:view")
    delete = AsyncMock()
    monkeypatch.setattr(ResultService, "delete", delete)
    result = feature_client.delete(BASE + f"/{UUID(int=7)}", headers=HEADERS)
    assert result.status_code == 204
    assert delete.call_args.args[2:] == (1, 5, UUID(int=7))


@pytest.mark.parametrize("body", [{"format": "xml"}, {"session_ids": ["invalid"]}, {"include_decrypted_answer_values": False, "unexpected": True}])
def test_export_rejects_invalid_input(feature_client, granted, body):
    granted.add("submission:view")
    assert feature_client.post(BASE + "/export", headers=HEADERS, json=body).status_code == 400


def test_public_directory_is_anonymous(feature_client, monkeypatch):
    listing = AsyncMock(return_value={"items": [], "total": 0, "page": 2, "page_size": 10})
    monkeypatch.setattr("app.features.respondent.services.resolution.list_public_surveys", listing)
    result = feature_client.get("/respondent/surveys?page=2&page_size=10")
    assert result.status_code == 200
    assert result.json()["page"] == 2
    assert listing.call_args.args[1:] == (2, 10)


@pytest.mark.parametrize("query", ["page=0", "page_size=101", "page_size=0"])
def test_directory_pagination_validation(feature_client, query):
    assert feature_client.get("/respondent/surveys?" + query).status_code == 400


def test_ai_route(feature_client, monkeypatch):
    generate = AsyncMock(return_value=SurveyContent.model_validate(CONTENT))
    monkeypatch.setattr(AIImportService, "generate", generate)
    assert feature_client.post("/surveys/ai-import", json={"prompt": "Feedback"}).status_code == 401
    assert feature_client.post("/surveys/ai-import", headers={"Authorization": "Bearer machine"}, json={"prompt": "Feedback"}).status_code == 403
    result = feature_client.post("/surveys/ai-import", headers=HEADERS, json={"prompt": " Feedback "})
    assert result.status_code == 200
    assert result.json()["content"]["title"] == "Feedback"
    generate.assert_awaited_once_with("Feedback")


@pytest.mark.parametrize("prompt", [" ", "x" * 4001])
def test_ai_prompt_validation(feature_client, prompt):
    assert feature_client.post("/surveys/ai-import", headers=HEADERS, json={"prompt": prompt}).status_code == 400


def test_ai_unconfigured(feature_client):
    assert feature_client.post("/surveys/ai-import", headers=HEADERS, json={"prompt": "Feedback"}).status_code == 503


@pytest.mark.parametrize(
    "status,output", [("incomplete", json.dumps(CONTENT)), ("completed", "{}"), ("completed", '{"title":"Empty","sections":[]}')]
)
def test_ai_rejects_incomplete_or_invalid_drafts(status, output):
    client: Any = SimpleNamespace(responses=SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(status=status, output_text=output))))
    with pytest.raises(SurveyGenerationFailedError):
        asyncio.run(AIImportService(client, "test-model").generate("Feedback"))


def test_ai_validates_output_and_disables_storage():
    create = AsyncMock(return_value=SimpleNamespace(status="completed", output_text=json.dumps(CONTENT)))
    client: Any = SimpleNamespace(responses=SimpleNamespace(create=create))
    assert asyncio.run(AIImportService(client, "test-model").generate("Feedback")).title == "Feedback"
    assert create.call_args.kwargs["store"] is False


def test_ai_provider_error_is_sanitized():
    create = AsyncMock(side_effect=APIConnectionError(message="secret prompt", request=httpx.Request("POST", "https://api.openai.com")))
    client: Any = SimpleNamespace(responses=SimpleNamespace(create=create))
    with pytest.raises(SurveyGenerationFailedError) as raised:
        asyncio.run(AIImportService(client, "test-model").generate("Feedback"))
    assert raised.value.__suppress_context__
    assert "secret" not in raised.value.detail
    with pytest.raises(SurveyGenerationUnavailableError):
        asyncio.run(AIImportService(None, "test-model").generate("Feedback"))


def test_export_plaintext_is_explicit_and_csv_is_safe():
    session = session_read()
    fields = ((FIELD, "name"),)
    snapshot = msgspec.convert({"answers": [{"type": "string", "field_key": FIELD, "state": "answered", "answer_value": "=1+1"}]}, SubmissionSnapshot)
    assert answer_rows(session, fields, None)[0]["answer_value"] is None
    rows = answer_rows(session, fields, snapshot)
    assert json.loads(format_export(rows, "json", 5).body)[0]["answer_value"] == "=1+1"
    csv_row = next(csv.DictReader(io.StringIO(format_export(rows, "csv", 5).body)))
    assert csv_row["answer_value"] == "'=1+1"


def export_reads(monkeypatch, sessions: int = 1) -> AsyncMock:
    """One batch of sessions on version 2, then none; returns the document read."""
    batch = [
        SimpleNamespace(SubmissionSession=session_record(), SurveyKeyVersion=SimpleNamespace(survey_id=5, version=1), version_number=2)
        for _ in range(sessions)
    ]
    monkeypatch.setattr("app.features.submissions.repository.export_batch", AsyncMock(side_effect=[batch, []]))
    documents = AsyncMock(return_value={SurveyVersionId(2): ((FIELD, "name"),)})
    monkeypatch.setattr("app.features.submissions.repository.get_export_fields", documents)
    return documents


def test_export_does_not_decrypt_by_default(monkeypatch):
    export_reads(monkeypatch)
    recovery: Any = SimpleNamespace(decrypt=AsyncMock(), locator=AsyncMock())
    exported = asyncio.run(ResultService(recovery).export(AsyncMock(), AsyncMock(), ProjectId(1), SurveyId(5), ExportResultsRequest(format="json")))
    assert json.loads(exported.body)[0]["answer_value"] is None
    recovery.decrypt.assert_not_awaited()
    recovery.locator.assert_not_awaited()


def test_delete_erases_before_core_delete(monkeypatch, transaction):
    steps = []
    material = SimpleNamespace(SubmissionSession=SimpleNamespace(protocol_version=1), SurveyKeyVersion=object())
    monkeypatch.setattr("app.features.submissions.repository.get_material", AsyncMock(return_value=material))

    async def erase(*args):
        steps.append("response")

    async def delete(*args):
        assert response.outcome == "committed"
        steps.append("core")

    monkeypatch.setattr(responses, "erase_response", erase)
    monkeypatch.setattr("app.features.submissions.repository.delete_session", delete)
    response = type(transaction)()
    asyncio.run(
        ResultService(AsyncMock(locator=AsyncMock(return_value=b"L" * 32))).delete(
            transaction, response, ProjectId(1), SurveyId(5), SubmissionSessionId(UUID(int=7))
        )
    )
    assert steps == ["response", "core"]
    assert transaction.outcome == "committed"


def test_delete_missing_or_wrong_scope_never_erases(monkeypatch, transaction):
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr("app.features.submissions.repository.get_material", lookup)
    erase = AsyncMock()
    monkeypatch.setattr(responses, "erase_response", erase)
    with pytest.raises(ResponseNotFoundError):
        asyncio.run(ResultService(AsyncMock()).delete(transaction, type(transaction)(), ProjectId(1), SurveyId(5), SubmissionSessionId(UUID(int=7))))
    assert lookup.call_args.args[1:] == (1, 5, UUID(int=7))
    assert lookup.call_args.kwargs == {"lock": True}
    erase.assert_not_awaited()
    assert transaction.outcome == "rolled back"


def test_erasure_blocks_future_saves_without_retaining_ciphertext():
    session = AsyncMock()
    asyncio.run(responses.erase_response(session, ResponseLocator(b"L" * 32), ProtocolVersion(1)))
    statement = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert "ON CONFLICT" in str(statement)
    assert statement.params["revision"] == MAX_REVISION
    assert statement.params["encrypted_payload"] == b"\x00"


def test_delete_response_failure_preserves_core(monkeypatch, transaction):
    material = SimpleNamespace(SubmissionSession=SimpleNamespace(protocol_version=1), SurveyKeyVersion=object())
    monkeypatch.setattr("app.features.submissions.repository.get_material", AsyncMock(return_value=material))
    monkeypatch.setattr(responses, "erase_response", AsyncMock(side_effect=RuntimeError("response unavailable")))
    delete = AsyncMock()
    monkeypatch.setattr("app.features.submissions.repository.delete_session", delete)
    with pytest.raises(RuntimeError, match="response unavailable"):
        asyncio.run(ResultService(AsyncMock()).delete(transaction, type(transaction)(), ProjectId(1), SurveyId(5), SubmissionSessionId(UUID(int=7))))
    assert transaction.outcome == "rolled back"
    delete.assert_not_awaited()


def test_empty_survey_still_exports_session():
    rows = answer_rows(session_read(), (), None)
    assert len(rows) == 1
    assert rows[0]["session_id"] == str(UUID(int=7))
    assert rows[0]["field_key"] is None


def test_configured_openai_client_lifecycle(mock_user_auth, monkeypatch):

    provider = AsyncOpenAI(api_key="test-key")
    monkeypatch.setattr("app.core.app.AsyncOpenAI", lambda **kwargs: provider)
    with TestClient(create_app(make_settings(openai={"api_key": "test-key"}))) as client:
        assert client.get("/health/live").status_code == 200
        assert not provider.is_closed()
    assert provider.is_closed()


def test_export_explicitly_includes_decrypted_answers(monkeypatch):
    documents = export_reads(monkeypatch, sessions=3)
    snapshot = msgspec.convert({"answers": [{"type": "string", "field_key": FIELD, "state": "answered", "answer_value": "Good"}]}, SubmissionSnapshot)
    stored = AsyncMock(return_value={b"L" * 32: object()})
    monkeypatch.setattr(responses, "get_responses", stored)
    recovery: Any = SimpleNamespace(
        locator=AsyncMock(return_value=b"L" * 32),
        decrypt=AsyncMock(return_value=snapshot),
        keys=SimpleNamespace(linkage=AsyncMock(return_value=b"K" * 32), private=AsyncMock(return_value=object())),
    )
    exported = asyncio.run(
        ResultService(recovery).export(
            AsyncMock(), AsyncMock(), ProjectId(1), SurveyId(5), ExportResultsRequest(format="json", include_decrypted_answer_values=True)
        )
    )
    assert [row["answer_value"] for row in json.loads(exported.body)] == ["Good"] * 3
    # One document read and one response read for the whole batch.
    documents.assert_awaited_once()
    stored.assert_awaited_once()
    assert recovery.decrypt.await_count == 3
    recovery.keys.linkage.assert_awaited_once()
    recovery.keys.private.assert_awaited_once()


def test_public_directory_queries_only_public_surveys():
    session = AsyncMock()
    session.scalars.return_value = []
    assert asyncio.run(public_repository.list_public(session, 20, 10)) == []
    statement = session.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert statement.params["visibility_1"] == "public"
    assert 20 in statement.params.values()
    assert 10 in statement.params.values()


def test_export_selection_is_scoped_and_empty_means_empty():
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(all=lambda: [])
    assert asyncio.run(result_repository.export_batch(session, ProjectId(1), SurveyId(5), [], None)) == []
    statement = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert statement.params["project_id_1"] == 1
    assert statement.params["survey_id_2"] == 5
    assert statement.params["id_1"] == []


def test_result_returns_the_recovered_canonical_snapshot(monkeypatch):
    snapshot = msgspec.convert({"answers": [{"type": "string", "field_key": FIELD, "state": "answered", "answer_value": "Good"}]}, SubmissionSnapshot)
    material = SimpleNamespace(SubmissionSession=session_record(), SurveyKeyVersion=object(), SurveyVersion=SimpleNamespace(version_number=2))
    monkeypatch.setattr(result_repository, "get_material", AsyncMock(return_value=material))
    monkeypatch.setattr(responses, "get_response", AsyncMock(return_value=SimpleNamespace(revision=3)))
    recovery: Any = SimpleNamespace(locator=AsyncMock(return_value=b"L" * 32), decrypt=AsyncMock(return_value=snapshot))
    result = asyncio.run(ResultService(recovery).get(AsyncMock(), AsyncMock(), ProjectId(1), SurveyId(5), material.SubmissionSession.id))
    assert result.snapshot is snapshot
    assert json.loads(msgspec.json.encode(result))["snapshot"] == json.loads(msgspec.json.encode(snapshot))


@pytest.mark.parametrize(
    "answer_type,value,expected_cell",
    [
        ("date", "2026-12-11", "2026-12-11"),
        ("choice_set", [0, 1], "[0, 1]"),
        ("matching", {"pairs": [{"prompt_key": 0, "match_key": 1}]}, '{"pairs": [{"prompt_key": 0, "match_key": 1}]}'),
        ("cleared", None, ""),
    ],
)
def test_typed_answers_keep_their_json_and_csv_export_values(answer_type, value, expected_cell):
    answer = {"type": answer_type, "field_key": FIELD, "state": "cleared" if answer_type == "cleared" else "answered"}
    if answer_type != "cleared":
        answer["answer_value"] = value
    snapshot = msgspec.convert({"answers": [answer]}, SubmissionSnapshot)
    rows = answer_rows(session_read(), ((FIELD, "name"),), snapshot)
    assert json.loads(format_export(rows, "json", 5).body)[0]["answer_value"] == value
    csv_row = next(csv.DictReader(io.StringIO(format_export(rows, "csv", 5).body)))
    assert csv_row["answer_value"] == expected_cell
    assert csv_row["state"] == ("cleared" if answer_type == "cleared" else "answered")
