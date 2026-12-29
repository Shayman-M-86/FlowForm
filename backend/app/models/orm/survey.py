from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Dialect,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, QueryableAttribute, mapped_column, relationship
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.types import TypeDecorator, TypeEngine

from app.models.orm.base import CoreBase, TimestampMixin
from app.models.schema.enums import SurveyVersionStatus, SurveyVisibility
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import (
    DocumentRevision,
    ProjectId,
    ResponseStoreId,
    Slug,
    SurveyId,
    SurveyTitle,
    SurveyVersionId,
    SurveyVersionNumber,
    Timestamp,
    UserId,
)

if TYPE_CHECKING:
    from app.models.orm.user import User


class SurveyDocument(TypeDecorator[SurveyContent]):
    """A survey document: stored as JSON (JSONB on PostgreSQL) and read back
    as a validated SurveyContent."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine:
        return dialect.type_descriptor(JSONB() if dialect.name == "postgresql" else JSON())

    def process_bind_param(self, value: SurveyContent | None, dialect: Dialect) -> dict | None:
        return value.model_dump(mode="json") if value is not None else None

    def process_result_value(self, value: dict | None, dialect: Dialect) -> SurveyContent | None:
        return SurveyContent.model_validate(value) if value is not None else None


def document_json(column: QueryableAttribute[SurveyContent | None]) -> ColumnElement[str | None]:
    """A stored survey document as its JSON text, neither parsed nor validated;
    NULL when there is none. For a read that only sends the document on: every
    stored document was validated as it was written (``process_bind_param``)."""
    return func.nullif(sql_cast(column, Text), "null")


class Survey(TimestampMixin, CoreBase, kw_only=True):
    """A survey's identity and settings within a project.

    title is its current catalogue/Studio label. Published document headings
    belong to SurveyContent and stay pinned to their version.
    """

    __tablename__ = "surveys"

    id: Mapped[SurveyId] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    project_id: Mapped[ProjectId] = mapped_column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[SurveyTitle] = mapped_column(Text, nullable=False)
    visibility: Mapped[SurveyVisibility] = mapped_column(Text, default="link_only", nullable=False)
    public_slug: Mapped[Slug | None] = mapped_column(Text, nullable=True, default=None)
    default_response_store_id: Mapped[ResponseStoreId | None] = mapped_column(BigInteger, nullable=True, default=None)
    published_version_id: Mapped[SurveyVersionId | None] = mapped_column(BigInteger, nullable=True, default=None)
    created_by_user_id: Mapped[UserId | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        CheckConstraint(
            "(visibility = 'general' AND public_slug IS NOT NULL) OR (visibility = 'link_only' AND public_slug IS NULL)",
            name="ck_surveys_visibility",
        ),
        UniqueConstraint("public_slug", name="uq_surveys_public_slug"),
        UniqueConstraint("project_id", "id", name="uq_surveys_project_id_id"),
        # Deleting the store clears only default_response_store_id.
        ForeignKeyConstraint(
            ["project_id", "default_response_store_id"],
            ["response_stores.project_id", "response_stores.id"],
            ondelete="SET NULL (default_response_store_id)",
            name="fk_surveys_default_store_same_project",
        ),
        # Deferred — survey_versions table doesn't exist yet at Survey DDL time
        ForeignKeyConstraint(
            ["id", "published_version_id"],
            ["survey_versions.survey_id", "survey_versions.id"],
            # Clears only published_version_id; a bare SET NULL would also null id.
            ondelete="SET NULL (published_version_id)",
            name="fk_surveys_published_version_same_survey",
            use_alter=True,
        ),
    )

    # All versions of this survey
    versions: Mapped[list[SurveyVersion]] = relationship(
        "SurveyVersion",
        primaryjoin="Survey.id == SurveyVersion.survey_id",
        foreign_keys="[SurveyVersion.survey_id]",
        back_populates="survey",
        passive_deletes=True,
        init=False,
    )

    # The currently active published version — post_update defers the UPDATE
    # until after both Survey and SurveyVersion INSERTs are flushed, breaking
    # the insert-order cycle. Remove if integration tests show it's unnecessary.
    published_version: Mapped[SurveyVersion | None] = relationship(
        "SurveyVersion",
        primaryjoin="Survey.published_version_id == SurveyVersion.id",
        foreign_keys="[Survey.published_version_id]",
        post_update=True,
        init=False,
    )

    created_by: Mapped[User | None] = relationship("User", foreign_keys="[Survey.created_by_user_id]", init=False)


class SurveyVersion(TimestampMixin, CoreBase, kw_only=True):
    """A versioned survey document."""

    __tablename__ = "survey_versions"

    id: Mapped[SurveyVersionId] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    survey_id: Mapped[SurveyId] = mapped_column(BigInteger, ForeignKey("surveys.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[SurveyVersionNumber] = mapped_column(Integer, nullable=False)
    status: Mapped[SurveyVersionStatus] = mapped_column(Text, default="draft", nullable=False)
    revision: Mapped[DocumentRevision] = mapped_column(Integer, nullable=False, default=0)
    # Deferred, and raising if touched unloaded: reading a version parses and
    # validates its whole document, so only queries that use it load it
    # (``undefer``) and those that send it on read ``document_json`` instead.
    content: Mapped[SurveyContent | None] = mapped_column(SurveyDocument(), nullable=True, default=None, deferred=True, deferred_raiseload=True)
    # The compiled answer-definitions claim (app/capabilities/encryption/claims.py),
    # written when the version is published; session start copies it into the JWT.
    answer_definitions: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    published_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
    created_by_user_id: Mapped[UserId | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )
    deleted_at: Mapped[Timestamp | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    # Only necessary constraints live in SQLAlchemy; source of truth is the SQL schema file.
    __table_args__ = (
        UniqueConstraint("survey_id", "id", name="uq_survey_versions_survey_id_id"),
        UniqueConstraint("survey_id", "version_number", name="uq_survey_versions_survey_id_version_number"),
        CheckConstraint("status <> 'published' OR answer_definitions IS NOT NULL", name="ck_survey_versions_published_has_definitions"),
    )

    survey: Mapped[Survey] = relationship(
        "Survey",
        primaryjoin="SurveyVersion.survey_id == Survey.id",
        foreign_keys="[SurveyVersion.survey_id]",
        back_populates="versions",
        init=False,
    )

    created_by: Mapped[User | None] = relationship("User", foreign_keys="[SurveyVersion.created_by_user_id]", init=False)
