"""Partial updates with JSON merge-patch semantics, shared by every PATCH request."""

from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, model_validator


class PatchRequest(BaseModel):
    """An omitted field is unchanged and ``null`` clears one. Only the fields in
    ``clearable`` may be cleared, and a request changes at least one field.

    Fields are declared ``T | None = None``; read the changes with
    ``model_dump(exclude_unset=True)``.
    """

    model_config = ConfigDict(extra="forbid")

    clearable: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def valid_changes(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        cleared = {name for name in self.model_fields_set if getattr(self, name) is None} - self.clearable
        if cleared:
            raise ValueError(f"cannot be null: {', '.join(sorted(cleared))}")
        return self
