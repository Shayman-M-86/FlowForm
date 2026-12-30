"""A survey document a response only passes on is sent as the JSON text it is
stored as: read with ``document_json``, wrapped by ``stored_document``, never
parsed or validated again. Publishing parses the same text once, to compile
the answer definitions the version stores."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock

import msgspec
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, insert, select

from app.features.submissions import repository as submissions
from app.features.surveys.services import versions
from app.models.orm import document_json
from app.models.orm.survey import SurveyDocument
from app.models.schema.responses import stored_document
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SurveyId, SurveyVersionId

DOCUMENT = SurveyContent.model_validate(json.loads((Path(__file__).parent / "fixtures/frontend-contracts.json").read_text())["survey_document"])
NOW = datetime.now(UTC)


def read_back(content: SurveyContent | None) -> str | None:
    """Store ``content`` through the column type and read it back as ``document_json`` does."""
    table = Table("documents", MetaData(), Column("id", Integer, primary_key=True), Column("content", SurveyDocument()))
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        table.create(connection)
        connection.execute(insert(table).values(id=1, content=content))
        # document_json takes the ORM attribute; a Core column compiles the same.
        return connection.execute(select(document_json(cast(Any, table.c.content)))).scalar_one()


def test_a_stored_document_is_sent_as_the_json_it_was_stored_as_and_none_as_null():
    text = read_back(DOCUMENT)
    assert text is not None
    sent = msgspec.json.encode({"content": stored_document(text)})
    assert json.loads(sent)["content"] == DOCUMENT.model_dump(mode="json")
    assert read_back(None) is None, "no document reads as null, not the JSON null text"


def test_version_detail_sends_the_stored_text_or_null():
    for content_json in [json.dumps(DOCUMENT.model_dump(mode="json")), None]:
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "id": 40,
            "version_number": 2,
            "revision": 1,
            "status": "draft",
            "published_at": None,
            "created_at": NOW,
            "updated_at": NOW,
            "content": content_json,
        }
        sent = json.loads(msgspec.json.encode(asyncio.run(versions.get_version(conn, SurveyId(5), 2))))
        assert sent["content"] == (None if content_json is None else json.loads(content_json))
        assert sent["id"] == 40 and sent["revision"] == 1


def test_export_extracts_ordered_field_identities_from_stored_text():
    text = DOCUMENT.model_dump_json()
    session = AsyncMock()
    session.fetch.return_value = [
        (SurveyVersionId(1), text),
        (SurveyVersionId(2), None),
        (SurveyVersionId(3), '{"title":"Empty","sections":[]}'),
    ]
    result = asyncio.run(submissions.get_export_fields(session, SurveyId(5), {SurveyVersionId(1), SurveyVersionId(2), SurveyVersionId(3)}))
    assert result == {
        1: tuple((field.key, field.id) for field in DOCUMENT.input_fields()),
        2: (),
        3: (),
    }
    # Selecting the text expression avoids the ORM type's full document validation.
    assert "content::text" in session.fetch.call_args.args[0]
