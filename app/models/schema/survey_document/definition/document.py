"""Canonical survey document hierarchy, independent of transport and storage."""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from app.models.schema.enums import NoticeTone
from app.models.schema.limits import MAX_FIELDS
from app.models.schema.survey_document.definition.base import DataModel
from app.models.schema.survey_document.definition.conditions import SurveyWorkflow
from app.models.schema.survey_document.definition.fields import SurveyField
from app.models.schema.survey_document.types import (
    LIMITED_LIST,
    SURVEY_BLOCKS,
    ContentText,
    HeadingLevel,
    LongString,
    NoticeTitle,
    ReadableId,
    SectionTitle,
)
from app.models.schema.types import SurveyTitle


class HeadingContent(DataModel):
    """Heading text and level."""

    text: ContentText
    level: HeadingLevel


class TextContent(DataModel):
    """Paragraph text."""

    text: ContentText


class NoticeContent(DataModel):
    """Notice presentation and text."""

    tone: NoticeTone
    title: NoticeTitle
    text: ContentText


class HeadingBlock(DataModel):
    """Heading content block."""

    id: ReadableId
    type: Literal["heading"]
    content: HeadingContent


class ParagraphBlock(DataModel):
    """Paragraph content block."""

    id: ReadableId
    type: Literal["paragraph"]
    content: TextContent


class NoticeBlock(DataModel):
    """Notice content block."""

    id: ReadableId
    type: Literal["notice"]
    content: NoticeContent


class DividerBlock(DataModel):
    """Visual separator."""

    id: ReadableId
    type: Literal["divider"]


class InputBlock(DataModel):
    """A block containing an answerable field."""

    id: ReadableId
    type: Literal["input"]
    field: SurveyField


Block = Annotated[
    HeadingBlock | ParagraphBlock | NoticeBlock | DividerBlock | InputBlock,
    Field(discriminator="type", title="SurveyBlock"),
]


class SurveySection(DataModel):
    """An ordered group of survey blocks."""

    id: ReadableId
    title: SectionTitle
    description: LongString | None = None
    blocks: Annotated[list[Block], SURVEY_BLOCKS]


class SurveyContent(DataModel):
    """Portable authored survey content: at most MAX_FIELDS answerable fields,
    each with its own key and its own readable id. Its title is the versioned
    respondent heading, independent of the survey's current catalogue label."""

    title: SurveyTitle
    description: Annotated[str, StringConstraints(max_length=1000)] | None = None
    sections: Annotated[list[SurveySection], LIMITED_LIST]
    workflow: SurveyWorkflow | None = None

    # flowcheck: ignore[FF-R1-002] also how the surveys publishing compiler walks the fields
    def input_fields(self) -> list[SurveyField]:
        """The answerable fields, in document order."""
        return [block.field for section in self.sections for block in section.blocks if isinstance(block, InputBlock)]

    @model_validator(mode="after")
    def fields_are_limited_and_distinct(self) -> Self:
        fields = self.input_fields()
        if len(fields) > MAX_FIELDS:
            raise ValueError(f"a survey has at most {MAX_FIELDS} answerable fields")
        if len({field.key for field in fields}) != len(fields):
            raise ValueError("duplicate field keys")
        if len({field.id for field in fields}) != len(fields):
            raise ValueError("duplicate field ids")
        return self
