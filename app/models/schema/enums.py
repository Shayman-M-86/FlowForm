"""Shared Literal enums for the schema layer.

Mirrors the values enforced by DB CHECK constraints. Defined here, below both
the ORM and API schema sub-layers, so each can import these aliases without
crossing sideways into the other (ORM must not import from api/, and api/ must
not import from orm/). These are plain Literal aliases, not Postgres ENUM
types — the DB columns stay TEXT/varchar with CHECK constraints.

When a DB constraint changes, update the matching Literal here so the ORM
mappings, the OpenAPI spec, and any generated TypeScript clients stay accurate.
"""

from typing import Literal

type ProjectMemberStatus = Literal["active", "suspended"]
type ProjectInvitationStatus = Literal["pending", "accepted", "declined", "revoked"]
type ResponseStoreType = Literal["platform_postgres", "external_postgres"]
type SurveyVisibility = Literal["private", "link_only", "public"]
type SurveyLinkType = Literal["general", "private", "authenticated"]
type SurveyLinkAssignmentSource = Literal["manual", "automated"]
type SurveyVersionStatus = Literal["draft", "published", "archived"]
type CanonicalSubjectFilter = Literal["canonical", "alias", "all"]
type SubmissionSessionStatus = Literal["in_progress", "completed", "abandoned"]

# Survey presentation vocabularies.
type NoticeTone = Literal["info", "success", "warning", "error"]
type NumberPresentation = Literal["input", "stepper"]
type RatingPresentation = Literal["slider", "stars", "scale"]
type SingleChoicePresentation = Literal["radio", "dropdown", "buttons", "cards"]
type MultipleChoicePresentation = Literal["checkboxes", "buttons", "cards"]
type MatchingPresentation = Literal["dropdown", "drag_and_drop"]
type BooleanPresentation = Literal["yes_no", "toggle"]
type DatePresentation = Literal["calendar", "input"]

# Permission names. Routes reference them through PERMISSIONS in
# app/models/schema/permissions.py (also re-exported by the permission guard package).
type ProjectPermission = Literal[
    "project:edit",
    "project:delete",
    "project:manage_members",
    "project:manage_roles",
    "survey:view",
    "survey:create",
    "survey:edit",
    "survey:delete",
    "survey:publish",
    "survey:archive",
    "submission:view",
]
type SurveyPermission = Literal[
    "survey:view",
    "survey:create",
    "survey:edit",
    "survey:delete",
    "survey:publish",
    "survey:archive",
    "submission:view",
]
type PermissionName = ProjectPermission | SurveyPermission
