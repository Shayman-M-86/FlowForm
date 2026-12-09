"""Portable answer rows and downloadable CSV/JSON. Plaintext is opt-in."""

import csv
import io
import json
from typing import Literal

from app.features.submissions.schemas import ResultsExport, SubmissionSessionSummary
from app.models.schema.survey_document import SurveyContent
from app.models.schema.survey_document.validation.submissions import SubmissionSnapshot

COLUMNS = (
    "session_id",
    "subject_id",
    "link_id",
    "version_number",
    "status",
    "started_at",
    "completed_at",
    "field_uuid",
    "field_id",
    "state",
    "answer_value",
)


def answer_rows(session: SubmissionSessionSummary, content: SurveyContent | None, snapshot: SubmissionSnapshot | None) -> list[dict]:
    answers = {answer.field_uuid: answer.model_dump(mode="json") for answer in snapshot.answers} if snapshot else {}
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
    for field in content.input_fields() if content else []:
        answer = answers.get(field.uuid, {})
        rows.append(
            metadata | {"field_uuid": str(field.uuid), "field_id": field.id, "state": answer.get("state"), "answer_value": answer.get("answer_value")}
        )
    return rows or [metadata | {"field_uuid": None, "field_id": None, "state": None, "answer_value": None}]


def csv_cell(value: object) -> str:
    text = "" if value is None else json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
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
