"""Portable answer rows and downloadable CSV/JSON. Plaintext is opt-in."""

import csv
import io
import json
from typing import Literal

from app.features.submission_results.schemas import ResponseRead, ResultsExport, SessionRead
from app.models.schema.survey_document import SurveyContent

COLUMNS = ("session_id", "subject_id", "survey_version_id", "status", "started_at", "completed_at", "field_uuid", "field_id", "state", "answer_value")


def answer_rows(session: SessionRead, content: SurveyContent | None, response: ResponseRead | None) -> list[dict]:
    answers = {answer.field_uuid: answer.model_dump(mode="json") for answer in response.snapshot.answers} if response and response.snapshot else {}
    metadata = {
        "session_id": str(session.id),
        "subject_id": str(session.project_subject_id) if session.project_subject_id else None,
        "survey_version_id": session.survey_version_id,
        "status": session.session_status,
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
