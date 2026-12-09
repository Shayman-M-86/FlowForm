"""A survey document a response only passes on is sent as the JSON text it is
stored as: read with ``document_json``, wrapped by ``stored_document``, never
parsed or validated again. Session start still validates the same text for
the answer definitions it compiles."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import msgspec
import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, insert, select

from app.features.surveys.services import versions
from app.models.orm import document_json
from app.models.orm.survey import SurveyDocument
from app.models.schema.responses import stored_document
from app.models.schema.survey_document import SurveyContent
from tests.test_submission_latency import survey_data

DOCUMENT = SurveyContent.model_validate(survey_data(5)[0])
NOW = datetime.now(UTC)


def read_back(content: SurveyContent | None) -> str | None:
    """Store ``content`` through the column type and read it back as ``document_json`` does."""
    table = Table("documents", MetaData(), Column("id", Integer, primary_key=True), Column("content", SurveyDocument()))
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        table.create(connection)
        connection.execute(insert(table).values(id=1, content=content))
        return connection.execute(select(document_json(table.c.content))).scalar_one()  # type: ignore[arg-type]


def test_a_stored_document_is_sent_as_the_json_it_was_stored_as():
    text = read_back(DOCUMENT)
    assert text is not None
    sent = msgspec.json.encode({"content": stored_document(text)})
    assert json.loads(sent)["content"] == DOCUMENT.model_dump(mode="json")


def test_no_document_reads_as_null_not_the_json_null_text():
    assert read_back(None) is None


def version_row(content_json):
    version = SimpleNamespace(id=40, version_number=2, revision=1, status="draft", published_at=None, created_at=NOW, updated_at=NOW)
    return SimpleNamespace(SurveyVersion=version, content_json=content_json)


@pytest.mark.parametrize("content_json", [json.dumps(DOCUMENT.model_dump(mode="json")), None])
def test_version_detail_sends_the_stored_text_or_null(monkeypatch, content_json):
    async def get_version_detail(session, survey_id, version_number):
        return version_row(content_json)

    monkeypatch.setattr(versions.repository, "get_version_detail", get_version_detail)
    detail = asyncio.run(versions.get_version(None, 5, 2))  # type: ignore[arg-type]
    sent = json.loads(msgspec.json.encode(detail))
    assert sent["content"] == (None if content_json is None else json.loads(content_json))
    assert sent["id"] == 40 and sent["revision"] == 1
