"""ORM mappings for the core and response databases."""  # flowcheck: ignore[FF-C-005] imports every model module so Alembic sees each table

from app.models.orm.audit_log import AuditLog
from app.models.orm.base import CoreBase, ResponseBase, TimestampMixin
from app.models.orm.invitation import ProjectInvitation
from app.models.orm.linkage_key_version import LinkageKeyVersion
from app.models.orm.permission import Permission
from app.models.orm.project import (
    Project,
    ProjectMembership,
    ProjectRole,
    project_role_permissions,
)
from app.models.orm.project_participant import ProjectParticipant
from app.models.orm.project_subject import (
    ProjectSubject,
    ProjectSubjectIdentity,
    ProjectSubjectToken,
)
from app.models.orm.response_store import ResponseStore
from app.models.orm.subject_ip_observation import SubjectIpObservation
from app.models.orm.submission_answer_slot import SubmissionAnswerSlot
from app.models.orm.submission_session import SubmissionEvent, SubmissionSession
from app.models.orm.survey import Survey, SurveyVersion
from app.models.orm.survey_encryption_key import SurveyEncryptionKey
from app.models.orm.survey_link import SurveyLink
from app.models.orm.survey_role import (
    SurveyMembershipRole,
    SurveyRole,
    survey_role_permissions,
)
from app.models.orm.user import User

__all__ = (
    "AuditLog",
    "CoreBase",
    "LinkageKeyVersion",
    "Permission",
    "Project",
    "ProjectInvitation",
    "ProjectMembership",
    "ProjectParticipant",
    "ProjectRole",
    "ProjectSubject",
    "ProjectSubjectIdentity",
    "ProjectSubjectToken",
    "ResponseBase",
    "ResponseStore",
    "SubjectIpObservation",
    "SubmissionAnswerSlot",
    "SubmissionEvent",
    "SubmissionSession",
    "Survey",
    "SurveyEncryptionKey",
    "SurveyLink",
    "SurveyMembershipRole",
    "SurveyRole",
    "SurveyVersion",
    "TimestampMixin",
    "User",
    "project_role_permissions",
    "survey_role_permissions",
)
