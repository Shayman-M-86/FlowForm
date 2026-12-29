"""Paged listings: the query parameters a listing route takes and the page it
returns. Routes default them: ``search: Search = None, page: PageNumber = 1,
page_size: PageSize = DEFAULT_PAGE_SIZE``."""

from typing import Annotated

import msgspec
from litestar.params import Parameter

from app.models.schema.limits import SHORT_TEXT

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20

PageNumber = Annotated[int, Parameter(ge=1)]
PageSize = Annotated[int, Parameter(ge=1, le=MAX_PAGE_SIZE)]
Search = Annotated[str | None, Parameter(min_length=1, max_length=SHORT_TEXT)]


class PageResponse(msgspec.Struct):
    """One page of a listing, and the number of items in all its pages.

    Each listing subclasses it with its ``items`` (``SubjectPageResponse``), so
    OpenAPI names every page type plainly and keeps its item type."""

    total: int
    page: int
    page_size: int


def offset(page: int, page_size: int) -> int:
    return (page - 1) * page_size
