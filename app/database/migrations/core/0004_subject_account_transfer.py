"""Check account ownership uniqueness after a complete atomic start statement."""

from alembic import op

revision = "core_0004"
down_revision = "core_0003"
branch_labels = None
depends_on = None


# flowcheck: ignore[FF-R8-001] reached through Alembic revision callbacks
def ownership(deferrable: bool) -> None:
    op.execute("ALTER TABLE project_subjects DROP CONSTRAINT uq_project_subjects_project_user")
    op.execute(
        "ALTER TABLE project_subjects ADD CONSTRAINT uq_project_subjects_project_user "
        "UNIQUE (project_id, user_id)" + (" DEFERRABLE INITIALLY IMMEDIATE" if deferrable else "")
    )


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def upgrade() -> None:
    ownership(True)


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def downgrade() -> None:
    ownership(False)
