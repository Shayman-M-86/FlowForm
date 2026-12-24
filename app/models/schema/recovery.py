"""Typed projections for key publication, response recovery and retention."""

import msgspec

from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.types import (
    ProtocolVersion,
    SubjectId,
    SubmissionSessionId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyVersionId,
    SurveyVersionNumber,
    Timestamp,
)


class LinkageKey(msgspec.Struct, frozen=True):
    survey_id: SurveyId
    version: SurveyKeyVersionId
    protocol_version: ProtocolVersion
    linkage_kms_key_arn: str
    wrapped_linkage_private_key: bytes


class RecoveryKey(LinkageKey, frozen=True):
    wrapped_private_key: bytes
    encryption_kms_key_arn: str


class NewSurveyKey(RecoveryKey, frozen=True):
    public_key: bytes
    linkage_public_key: bytes


class LocatorMaterial(msgspec.Struct, frozen=True):
    id: SubmissionSessionId
    survey_id: SurveyId
    key_version: SurveyKeyVersionId
    protocol_version: ProtocolVersion
    store_namespace: str
    protected_response_locator: bytes
    key_protocol_version: ProtocolVersion
    linkage_kms_key_arn: str
    wrapped_linkage_private_key: bytes

    @property
    def linkage_key(self) -> LinkageKey:
        return LinkageKey(self.survey_id, self.key_version, self.key_protocol_version, self.linkage_kms_key_arn, self.wrapped_linkage_private_key)


class SessionMaterial(LocatorMaterial, frozen=True):
    survey_version_id: SurveyVersionId
    version_number: SurveyVersionNumber
    project_subject_id: SubjectId | None
    link_id: SurveyLinkId | None
    session_status: SubmissionSessionStatus
    started_at: Timestamp
    completed_at: Timestamp | None
    completion_revision: int | None
    expires_at: Timestamp
    session_public_key: bytes
    protected_private_key: bytes
    wrapped_private_key: bytes
    encryption_kms_key_arn: str

    @property
    def key(self) -> RecoveryKey:
        return RecoveryKey(
            self.survey_id,
            self.key_version,
            self.key_protocol_version,
            self.linkage_kms_key_arn,
            self.wrapped_linkage_private_key,
            self.wrapped_private_key,
            self.encryption_kms_key_arn,
        )
