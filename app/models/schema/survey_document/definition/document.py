"""Canonical survey document hierarchy, independent of transport and storage."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.models.schema.enums import NoticeTone
from app.models.schema.survey_document.base import DataModel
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
    """Portable authored survey content."""

    title: SurveyTitle
    description:  Annotated[str, StringConstraints(max_length=1000)] | None = None
    sections: Annotated[list[SurveySection], LIMITED_LIST]
    workflow: SurveyWorkflow | None = None
