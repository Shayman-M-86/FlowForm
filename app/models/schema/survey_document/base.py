"""The base of every survey-document model."""

from pydantic import BaseModel, ConfigDict

from app.models.schema.limits import LONG_TEXT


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
