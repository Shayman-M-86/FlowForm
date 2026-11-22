from sqlalchemy.orm import DeclarativeBase


class CoreBase(DeclarativeBase):
    """Base for projects, surveys, and other core entities."""


class ResponseBase(DeclarativeBase):
    """Base for survey response entities."""
