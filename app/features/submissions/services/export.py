"""Portable answer rows and downloadable CSV/JSON. Plaintext is opt-in."""

import csv
import io
import json
from collections.abc import Sequence
from typing import Literal

import msgspec
from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.encryption.keys import HybridPrivateKey
from app.capabilities.encryption.recovery import ResponseRecovery
from app.features.submissions.schemas import ExportFields, ResultsExport, SubmissionSessionSummary
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document.answers import ClearedAnswer
from app.models.schema.types import SubmissionSessionId, SurveyId, SurveyKeyVersionId
from app.repositories import responses

COLUMNS = (
    "session_id",
    "subject_id",
    "link_id",
    "version_number",
    "status",
    "started_at",
    "completed_at",
    "field_key",
    "field_id",
    "state",
    "answer_value",
)


def answer_rows(session: SubmissionSessionSummary, fields: ExportFields, snapshot: SubmissionSnapshot | None) -> list[dict]:
    answers = {answer.field_key: answer for answer in snapshot.answers} if snapshot else {}
    metadata = {
        "session_id": str(session.id),
        "subject_id": str(session.subject_id) if session.subject_id else None,
        "link_id": str(session.link_id) if session.link_id else None,
        "version_number": session.version_number,
        "status": session.status,
        "started_at": session.started_at.isoformat(),
        "completed_at": session.completed_at.isoformat() if session.completed_at else None,
    }
    rows = []
    for key, readable_id in fields:
        answer = answers.get(key)
        value = None if answer is None or isinstance(answer, ClearedAnswer) else msgspec.to_builtins(answer.answer_value)
        rows.append(metadata | {"field_key": key, "field_id": readable_id, "state": answer.state if answer else None, "answer_value": value})
    return rows or [metadata | dict.fromkeys(COLUMNS[7:])]


def csv_cell(value: object) -> str:
    text = "" if value is None else json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, tuple)) else str(value)
    # Spreadsheet programs interpret these prefixes as formulas, even in quoted cells.
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")) else text


def format_export(rows: list[dict], format: Literal["csv", "json"], survey_id: int) -> ResultsExport:
    if format == "json":
        return ResultsExport(json.dumps(rows, ensure_ascii=False), "application/json", f"survey-{survey_id}-results.json")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=COLUMNS)
    writer.writeheader()
    writer.writerows({key: csv_cell(value) for key, value in row.items()} for row in rows)
    return ResultsExport(output.getvalue(), "text/csv", f"survey-{survey_id}-results.csv")


async def batch_snapshots(
    response_session: AsyncSession, recovery: ResponseRecovery, batch: Sequence[Row]
) -> dict[SubmissionSessionId, SubmissionSnapshot]:
    """Recover one batch with one response read and one open per survey key.

    Key maps live only for this invocation; missing responses never open a
    survey private key. They are never retained on the shared capability.
    """
    linkage_keys: dict[tuple[SurveyId, SurveyKeyVersionId], HybridPrivateKey] = {}
    private_keys: dict[tuple[SurveyId, SurveyKeyVersionId], HybridPrivateKey] = {}
    locators = {}
    for row in batch:
        record, key = row.SubmissionSession, row.SurveyKeyVersion
        identity = (key.survey_id, key.version)
        if identity not in linkage_keys:
            linkage_keys[identity] = await recovery.keys.linkage(key)
        locators[record.id] = await recovery.locator(record, key, linkage=linkage_keys[identity])
    stored = await responses.get_responses(response_session, locators.values())
    snapshots = {}
    for row in batch:
        record, locator = row.SubmissionSession, locators[row.SubmissionSession.id]
        if (response := stored.get(bytes(locator))) is not None:
            key = row.SurveyKeyVersion
            identity = (key.survey_id, key.version)
            if identity not in private_keys:
                private_keys[identity] = await recovery.keys.private(key)
            snapshots[record.id] = await recovery.decrypt(record, key, response, locator, survey_private=private_keys[identity])
    return snapshots
