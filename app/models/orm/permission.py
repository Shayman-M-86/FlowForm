from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import CoreBase
from app.models.schema.enums import PermissionName
from app.models.schema.types import PermissionId


class Permission(CoreBase, kw_only=True):
    """A named permission that can be assigned to project or survey roles."""

    __tablename__ = "permissions"

    id: Mapped[PermissionId] = mapped_column(Integer, primary_key=True, init=False)
    name: Mapped[PermissionName] = mapped_column(String, unique=True, nullable=False)
