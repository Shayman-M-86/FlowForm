"""Compiled answer definitions on survey versions (submission profile 1, redrafted 10 December 2026).

Publishing writes each version's compiled answer-definitions claim, and session
start copies it into the submission JWT. The check is added NOT VALID, so a
version published before this revision does not block the upgrade; any later
write to a row must satisfy it. Such a version has no definitions and cannot
start sessions (its document predates integer keys); publish a new version.
"""

from alembic import op

revision = "core_0002"
down_revision = "core_0001"
branch_labels = None
depends_on = None


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def upgrade() -> None:
    op.execute("ALTER TABLE survey_versions ADD COLUMN answer_definitions TEXT")
    op.execute(
        "ALTER TABLE survey_versions ADD CONSTRAINT ck_survey_versions_published_has_definitions "
        "CHECK (status <> 'published' OR answer_definitions IS NOT NULL) NOT VALID"
    )


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def downgrade() -> None:
    op.execute("ALTER TABLE survey_versions DROP CONSTRAINT ck_survey_versions_published_has_definitions")
    op.execute("ALTER TABLE survey_versions DROP COLUMN answer_definitions")
