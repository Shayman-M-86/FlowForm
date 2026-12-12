"""Name the survey slug constraint used to translate write conflicts."""

from alembic import op

revision = "core_0005"
down_revision = "core_0004"
branch_labels = None
depends_on = None


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def upgrade() -> None:
    op.execute("ALTER TABLE surveys RENAME CONSTRAINT surveys_public_slug_key TO uq_surveys_public_slug")


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def downgrade() -> None:
    op.execute("ALTER TABLE surveys RENAME CONSTRAINT uq_surveys_public_slug TO surveys_public_slug_key")
