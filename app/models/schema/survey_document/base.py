"""Separate bases for authored document structures and response data."""

from typing import Any

from pydantic import BaseModel, ConfigDict, SerializerFunctionWrapHandler, model_serializer

from app.models.schema.limits import LONG_TEXT
from app.models.schema.survey_document.types import LONG_STRING_MAX


class DataModel(BaseModel):
    """A survey-document structure: unknown properties are refused, a string
    without its own limit is capped at ``LONG_TEXT``, numbers must be finite,
    and fields serialize by their aliases (``not`` in a condition)."""

    model_config = ConfigDict(
        str_max_length=LONG_TEXT,
        allow_inf_nan=False,
        extra="forbid",
        serialize_by_alias=True,
    )

    @model_serializer(mode="wrap")
    def omit_unset_optionals(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Leave out optional properties that are not set (None never carries
        meaning in the document), so a document serializes as it was authored."""
        return {key: value for key, value in handler(self).items() if value is not None}


class AnswerModel(BaseModel):
    """Survey-independent response data with platform limits and private errors."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        str_max_length=LONG_STRING_MAX,
        allow_inf_nan=False,
    )
