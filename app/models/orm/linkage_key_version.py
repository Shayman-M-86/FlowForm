import uuid

from sqlalchemy import Boolean, DateTime, SmallInteger, Text, UniqueConstraint, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import CoreBase
from app.models.schema.types import LinkageKeyVersionNumber, Timestamp


class LinkageKeyVersion(CoreBase, kw_only=True):
    """Maps an application linkage key version to its AWS Secrets Manager secret version."""

    __tablename__ = "linkage_key_versions"

    version: Mapped[LinkageKeyVersionNumber] = mapped_column(SmallInteger, primary_key=True)
    aws_secret_id: Mapped[str] = mapped_column(Text, nullable=False)
    aws_secret_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False, default=False)
    created_at: Mapped[Timestamp] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, init=False)

    __table_args__ = (UniqueConstraint("aws_secret_id", "aws_secret_version_id", name="uq_linkage_key_versions_aws_secret_version"),)
