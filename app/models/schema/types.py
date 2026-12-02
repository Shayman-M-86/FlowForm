"""Shared field types for the ORM and API layers."""  # flowcheck: ignore[FF-C-005] the field vocabulary every model and schema imports

# Each alias is a plain Python type with Pydantic constraints attached through
# ``Annotated``. Pydantic enforces the constraints wherever a model validates
# input. SQLAlchemy ignores them: ORM columns declare their SQL type explicitly
# (``mapped_column(Text)``), and no ``type_annotation_map`` is used.
#
# Constraints only protect paths that validate with Pydantic. Limits that must
# hold for every writer belong in a database CHECK constraint as well.

from typing import Annotated, Any, NewType

# flowcheck: ignore[FF-R3-001] routes ignore Pydantic constraints on path params, so each ID type declares its PathParameter beside the Pydantic one
from litestar.params import PathParameter
from pydantic import AwareDatetime, EmailStr, Field, StringConstraints

from app.models.schema.limits import LONG_TEXT, MEDIUM_TEXT, SHORT_TEXT


def str_cons(max_length: int, pattern: str | None = None) -> StringConstraints:
    """Required text: surrounding whitespace removed, then 1 to ``max_length``
    characters, optionally matching ``pattern``."""
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length, pattern=pattern)


# Identifiers
#
# Each entity has its own id type, so one entity's id cannot be passed where
# another's is expected: type checkers reject it, and FlowCheck traces each
# identity through the system (packages/flowcheck/src/flowcheck/system.toml).
#
# Values are positive database ids. A schema field states it with
# ``Annotated[SurveyId, Gt(0)]`` (Pyrefly rejects ``Field(gt=0)`` on a NewType);
# a route reading one from its path uses ``Path...Id``. Litestar enforces ``gt``
# on a NewType path parameter but leaves it out of the OpenAPI schema, so the
# schema states it as well.
ProjectId = NewType("ProjectId", int)
ProjectRoleId = NewType("ProjectRoleId", int)
MembershipId = NewType("MembershipId", int)
SurveyId = NewType("SurveyId", int)
SurveyVersionId = NewType("SurveyVersionId", int)
SurveyRoleId = NewType("SurveyRoleId", int)
SurveyLinkId = NewType("SurveyLinkId", int)
ResponseStoreId = NewType("ResponseStoreId", int)
UserId = NewType("UserId", int)
PermissionId = NewType("PermissionId", int)

POSITIVE = {"exclusiveMinimum": 0}
PathProjectId = Annotated[ProjectId, PathParameter(gt=0, schema_extra=POSITIVE)]
PathSurveyId = Annotated[SurveyId, PathParameter(gt=0, schema_extra=POSITIVE)]
# A positive id with no entity of its own: reviewed security code (contracts.py) uses it until re-reviewed.
type DatabaseId = Annotated[int, Field(gt=0)]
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
