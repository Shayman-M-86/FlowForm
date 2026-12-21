"""Migration coverage: permissions, exports, provider failures and ordered erasure."""

import asyncio
import csv
import io
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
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
from tests.conftest import Transaction, session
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


def test_result_routes_need_submission_view_and_valid_input(feature_client, monkeypatch, granted):
    for method, path, body in [("POST", BASE + "/export", {}), ("DELETE", BASE + f"/{UUID(int=7)}", None)]:
        assert feature_client.request(method, path, json=body).status_code == 401
        assert feature_client.request(method, path, json=body, headers=HEADERS).status_code == 403
    granted.add("submission:view")
    for body in [{"format": "xml"}, {"session_ids": ["invalid"]}, {"include_decrypted_answer_values": False, "unexpected": True}]:
        assert feature_client.post(BASE + "/export", headers=HEADERS, json=body).status_code == 400

    for format, media_type, content in [("csv", "text/csv", "session_id\r\n"), ("json", "application/json", "[]")]:
        export = AsyncMock(return_value=ResultsExport(content, media_type, f"results.{format}"))
        monkeypatch.setattr(ResultService, "export", export)
        result = feature_client.post(BASE + "/export", headers=HEADERS, json={"format": format, "session_ids": []})
        assert result.status_code == 200 and result.text == content
        assert "attachment" in result.headers["content-disposition"]
        assert result.headers["cache-control"] == "no-store"
        assert export.call_args.args[2:4] == (1, 5)
        assert export.call_args.args[4].session_ids == []

    delete = AsyncMock()
    monkeypatch.setattr(ResultService, "delete", delete)
    assert feature_client.delete(BASE + f"/{UUID(int=7)}", headers=HEADERS).status_code == 204
    assert delete.call_args.args[2:] == (1, 5, UUID(int=7))


def test_public_directory_is_anonymous_and_paged(feature_client, monkeypatch):
    listing = AsyncMock(return_value={"items": [], "total": 0, "page": 2, "page_size": 10})
    monkeypatch.setattr("app.features.respondent.services.resolution.list_public_surveys", listing)
    result = feature_client.get("/respondent/surveys?page=2&page_size=10")
    assert result.status_code == 200 and result.json()["page"] == 2
    assert listing.call_args.args[1:] == (2, 10)
    for query in ["page=0", "page_size=101", "page_size=0"]:
        assert feature_client.get("/respondent/surveys?" + query).status_code == 400


def test_public_directory_queries_only_public_surveys():
    session = AsyncMock()
    session.scalars.return_value = []
    assert asyncio.run(public_repository.list_public(session, 20, 10)) == []
    statement, parameters = session.scalars.call_args.args
    assert statement.compile(dialect=postgresql.dialect()).params["visibility_1"] == "general"
    assert parameters == {"offset": 20, "limit": 10}


# AI import


def test_ai_route(feature_client, monkeypatch):
    path = "/surveys/ai-import"
    assert feature_client.post(path, headers=HEADERS, json={"prompt": "Feedback"}).status_code == 503, "unconfigured"
    for prompt in [" ", "x" * 4001]:
        assert feature_client.post(path, headers=HEADERS, json={"prompt": prompt}).status_code == 400
    generate = AsyncMock(return_value=SurveyContent.model_validate(CONTENT))
    monkeypatch.setattr(AIImportService, "generate", generate)
    assert feature_client.post(path, json={"prompt": "Feedback"}).status_code == 401
    assert feature_client.post(path, headers={"Authorization": "Bearer machine"}, json={"prompt": "Feedback"}).status_code == 403
    result = feature_client.post(path, headers=HEADERS, json={"prompt": " Feedback "})
    assert result.status_code == 200 and result.json()["content"]["title"] == "Feedback"
    generate.assert_awaited_once_with("Feedback")


def generator(create: AsyncMock | None) -> AIImportService:
    return AIImportService(None if create is None else cast(AsyncOpenAI, SimpleNamespace(responses=SimpleNamespace(create=create))), "test-model")


def test_ai_validates_output_and_disables_storage():
    create = AsyncMock(return_value=SimpleNamespace(status="completed", output_text=json.dumps(CONTENT)))
    assert asyncio.run(generator(create).generate("Feedback")).title == "Feedback"
    assert create.call_args.kwargs["store"] is False
    for status, output in [("incomplete", json.dumps(CONTENT)), ("completed", "{}"), ("completed", '{"title":"Empty","sections":[]}')]:
        with pytest.raises(SurveyGenerationFailedError):
            asyncio.run(generator(AsyncMock(return_value=SimpleNamespace(status=status, output_text=output))).generate("Feedback"))


def test_ai_provider_error_is_sanitized():
    create = AsyncMock(side_effect=APIConnectionError(message="secret prompt", request=httpx.Request("POST", "https://api.openai.com")))
    with pytest.raises(SurveyGenerationFailedError) as raised:
        asyncio.run(generator(create).generate("Feedback"))
    assert raised.value.__suppress_context__
    assert "secret" not in raised.value.detail
    with pytest.raises(SurveyGenerationUnavailableError):
        asyncio.run(generator(None).generate("Feedback"))


def test_configured_openai_client_lifecycle(mock_user_auth, monkeypatch):
    provider = AsyncOpenAI(api_key="test-key")
    monkeypatch.setattr("app.core.app.AsyncOpenAI", lambda **kwargs: provider)
    with TestClient(create_app(make_settings(openai={"api_key": "test-key"}))) as client:
        assert client.get("/health/live").status_code == 200
        assert not provider.is_closed()
    assert provider.is_closed()


# Export


def one_answer(answer: dict) -> SubmissionSnapshot:
    return msgspec.convert({"answers": [answer]}, SubmissionSnapshot)


def test_export_rows_keep_typed_values_and_csv_is_safe():
    fields = ((FIELD, "name"),)
    assert answer_rows(session_read(), fields, None)[0]["answer_value"] is None
    empty = answer_rows(session_read(), (), None)
    assert len(empty) == 1 and empty[0]["session_id"] == str(UUID(int=7)) and empty[0]["field_key"] is None, "an empty survey still exports"
    for answer_type, value, expected_cell in [
        ("string", "=1+1", "'=1+1"),
        ("date", "2026-12-11", "2026-12-11"),
        ("choice_set", [0, 1], "[0, 1]"),
        ("matching", {"pairs": [{"prompt_key": 0, "match_key": 1}]}, '{"pairs": [{"prompt_key": 0, "match_key": 1}]}'),
        ("cleared", None, ""),
    ]:
        answer: dict[str, Any] = {"type": answer_type, "field_key": FIELD, "state": "cleared" if answer_type == "cleared" else "answered"}
        if answer_type != "cleared":
            answer["answer_value"] = value
        rows = answer_rows(session_read(), fields, one_answer(answer))
        assert json.loads(format_export(rows, "json", 5).body)[0]["answer_value"] == value
        csv_row = next(csv.DictReader(io.StringIO(format_export(rows, "csv", 5).body)))
        assert csv_row["answer_value"] == expected_cell
        assert csv_row["state"] == answer["state"]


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


def results(recovery: SimpleNamespace) -> ResultService:
    return ResultService(cast(Any, recovery))


def test_export_decrypts_only_when_asked(monkeypatch):
    export_reads(monkeypatch)
    recovery = SimpleNamespace(decrypt=AsyncMock(), locator=AsyncMock())
    exported = asyncio.run(results(recovery).export(AsyncMock(), AsyncMock(), ProjectId(1), SurveyId(5), ExportResultsRequest(format="json")))
    assert json.loads(exported.body)[0]["answer_value"] is None
    recovery.decrypt.assert_not_awaited()
    recovery.locator.assert_not_awaited()

    documents = export_reads(monkeypatch, sessions=3)
    stored = AsyncMock(return_value={b"L" * 32: object()})
    monkeypatch.setattr(responses, "get_responses", stored)
    recovery = SimpleNamespace(
        locator=AsyncMock(return_value=b"L" * 32),
        decrypt=AsyncMock(return_value=one_answer({"type": "string", "field_key": FIELD, "state": "answered", "answer_value": "Good"})),
        keys=SimpleNamespace(linkage=AsyncMock(return_value=object()), private=AsyncMock(return_value=object())),
    )
    request = ExportResultsRequest(format="json", include_decrypted_answer_values=True)
    exported = asyncio.run(results(recovery).export(AsyncMock(), AsyncMock(), ProjectId(1), SurveyId(5), request))
    assert [row["answer_value"] for row in json.loads(exported.body)] == ["Good"] * 3
    # One document read and one response read for the whole batch.
    documents.assert_awaited_once()
    stored.assert_awaited_once()
    assert recovery.decrypt.await_count == 3
    recovery.keys.linkage.assert_awaited_once()
    recovery.keys.private.assert_awaited_once()


def test_export_selection_is_scoped_and_empty_means_empty():
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(all=lambda: [])
    assert asyncio.run(result_repository.export_batch(session, ProjectId(1), SurveyId(5), [], None)) == []
    statement, parameters = session.execute.call_args.args
    assert {"project_id", "survey_id", "session_ids"} <= statement.compile(dialect=postgresql.dialect()).params.keys()
    assert (parameters["project_id"], parameters["survey_id"], parameters["session_ids"]) == (1, 5, [])


def test_result_returns_the_recovered_canonical_snapshot(monkeypatch):
    snapshot = one_answer({"type": "string", "field_key": FIELD, "state": "answered", "answer_value": "Good"})
    material = SimpleNamespace(SubmissionSession=session_record(), SurveyKeyVersion=object(), SurveyVersion=SimpleNamespace(version_number=2))
    monkeypatch.setattr(result_repository, "get_material", AsyncMock(return_value=material))
    monkeypatch.setattr(responses, "get_response", AsyncMock(return_value=SimpleNamespace(revision=3)))
    recovery = SimpleNamespace(locator=AsyncMock(return_value=b"L" * 32), decrypt=AsyncMock(return_value=snapshot))
    result = asyncio.run(results(recovery).get(AsyncMock(), AsyncMock(), ProjectId(1), SurveyId(5), material.SubmissionSession.id))
    assert result.snapshot is snapshot
    assert json.loads(msgspec.json.encode(result))["snapshot"] == json.loads(msgspec.json.encode(snapshot))


# Deletion


def delete(core: Transaction, response: Transaction, recovery: Any = None):
    service = ResultService(recovery or AsyncMock())
    return asyncio.run(service.delete(session(core), session(response), ProjectId(1), SurveyId(5), SubmissionSessionId(UUID(int=7))))


def test_delete_erases_the_response_before_deleting_the_core_session(monkeypatch):
    steps = []
    material = SimpleNamespace(SubmissionSession=SimpleNamespace(protocol_version=1), SurveyKeyVersion=object())
    monkeypatch.setattr("app.features.submissions.repository.get_material", AsyncMock(return_value=material))
    core, response = Transaction(), Transaction()

    async def erase(*args):
        steps.append("response")

    async def delete_session(*args):
        assert response.outcome == "committed"
        steps.append("core")

    monkeypatch.setattr(responses, "erase_response", erase)
    monkeypatch.setattr("app.features.submissions.repository.delete_session", delete_session)
    delete(core, response, AsyncMock(locator=AsyncMock(return_value=b"L" * 32)))
    assert steps == ["response", "core"] and core.outcome == "committed"

    core, failing = Transaction(), AsyncMock()
    monkeypatch.setattr(responses, "erase_response", AsyncMock(side_effect=RuntimeError("response unavailable")))
    monkeypatch.setattr("app.features.submissions.repository.delete_session", failing)
    with pytest.raises(RuntimeError, match="response unavailable"):
        delete(core, Transaction())
    assert core.outcome == "rolled back"
    failing.assert_not_awaited()


def test_delete_missing_or_wrong_scope_never_erases(monkeypatch, transaction):
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr("app.features.submissions.repository.get_material", lookup)
    erase = AsyncMock()
    monkeypatch.setattr(responses, "erase_response", erase)
    with pytest.raises(ResponseNotFoundError):
        delete(transaction, Transaction())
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
