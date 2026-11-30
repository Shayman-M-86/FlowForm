"""Shared field types for the ORM and API layers."""  # flowcheck: ignore[FF-C-005] the field vocabulary every model and schema imports

# Each alias is a plain Python type with Pydantic constraints attached through
# ``Annotated``. Pydantic enforces the constraints wherever a model validates
# input. SQLAlchemy ignores them: ORM columns declare their SQL type explicitly
# (``mapped_column(Text)``), and no ``type_annotation_map`` is used.
#
# Constraints only protect paths that validate with Pydantic. Limits that must
# hold for every writer belong in a database CHECK constraint as well.

from typing import Annotated, Any

# flowcheck: ignore[FF-R3-001] routes ignore Pydantic constraints on path params, so each ID type declares its PathParameter beside the Pydantic one
from litestar.params import PathParameter
from pydantic import AwareDatetime, EmailStr, Field, StringConstraints

from app.models.schema.limits import LONG_TEXT, MEDIUM_TEXT, SHORT_TEXT


def str_cons(max_length: int, pattern: str | None = None) -> StringConstraints:
    """Required text: surrounding whitespace removed, then 1 to ``max_length``
    characters, optionally matching ``pattern``."""
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length, pattern=pattern)


# Identifiers
type DatabaseId = Annotated[int, Field(gt=0)]
PathDatabaseId = Annotated[
    DatabaseId,
    PathParameter(gt=0),
]
type PublicId = Annotated[str, str_cons(SHORT_TEXT)]
type Auth0UserId = Annotated[str, str_cons(MEDIUM_TEXT)]

# Time
type Timestamp = AwareDatetime

# People
type Email = Annotated[EmailStr, StringConstraints(max_length=MEDIUM_TEXT)]
type DisplayName = Annotated[str, str_cons(SHORT_TEXT)]

# Names and text
type ProjectName = Annotated[str, str_cons(SHORT_TEXT)]
type RoleName = Annotated[str, str_cons(SHORT_TEXT)]
type RoleDescription = Annotated[str, StringConstraints(max_length=LONG_TEXT)]
type Slug = Annotated[str, str_cons(SHORT_TEXT, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]

# Surveys
type SurveyTitle = Annotated[str, str_cons(MEDIUM_TEXT)]
type SurveyVersionNumber = Annotated[int, Field(ge=1)]
type DocumentRevision = Annotated[int, Field(ge=0)]
type SurveyContent = dict[str, Any]
type SurveyLinkName = Annotated[str, str_cons(SHORT_TEXT)]
type SurveyLinkToken = Annotated[str, str_cons(MEDIUM_TEXT)]
