"""Asymmetric linkage keys (submission profile 1, redrafted 12 December 2026).

Each survey key version gets a hybrid linkage pair in place of the symmetric
K_link: PK_link seals each session's response locator, so session start needs
no KMS call, and the KMS-wrapped SK_link recovers it. A symmetric K_link cannot
become a key pair, and the locators sealed under it cannot be resealed without
opening each one, so the upgrade refuses to run while any key version exists.
"""

from alembic import op

revision = "core_0003"
down_revision = "core_0002"
branch_labels = None
depends_on = None


REFUSE_UPGRADE = (
    "DO $$ BEGIN IF EXISTS (SELECT 1 FROM survey_key_versions) THEN RAISE EXCEPTION "
    "'Survey key versions with a symmetric linkage key exist; migrate them explicitly before enabling asymmetric linkage'; "
    "END IF; END $$"
)
REFUSE_DOWNGRADE = (
    "DO $$ BEGIN IF EXISTS (SELECT 1 FROM survey_key_versions) THEN RAISE EXCEPTION "
    "'Survey key versions with a linkage key pair exist; they cannot become symmetric linkage keys'; "
    "END IF; END $$"
)


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def upgrade() -> None:
    op.execute("LOCK TABLE survey_key_versions IN ACCESS EXCLUSIVE MODE")
    op.execute(REFUSE_UPGRADE)
    op.execute("ALTER TABLE survey_key_versions DROP CONSTRAINT ck_survey_key_versions_wrapped_linkage_key_len")
    op.execute("ALTER TABLE survey_key_versions DROP COLUMN wrapped_linkage_key")
    op.execute(
        "ALTER TABLE survey_key_versions "
        "ADD COLUMN linkage_public_key BYTEA NOT NULL, "
        "ADD COLUMN wrapped_linkage_private_key BYTEA NOT NULL, "
        "ADD CONSTRAINT ck_survey_key_versions_linkage_public_key_len CHECK (octet_length(linkage_public_key) > 0), "
        "ADD CONSTRAINT ck_survey_key_versions_wrapped_linkage_private_key_len CHECK (octet_length(wrapped_linkage_private_key) > 0)"
    )


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def downgrade() -> None:
    op.execute("LOCK TABLE survey_key_versions IN ACCESS EXCLUSIVE MODE")
    op.execute(REFUSE_DOWNGRADE)
    op.execute("ALTER TABLE survey_key_versions DROP CONSTRAINT ck_survey_key_versions_linkage_public_key_len")
    op.execute("ALTER TABLE survey_key_versions DROP CONSTRAINT ck_survey_key_versions_wrapped_linkage_private_key_len")
    op.execute("ALTER TABLE survey_key_versions DROP COLUMN linkage_public_key, DROP COLUMN wrapped_linkage_private_key")
    op.execute(
        "ALTER TABLE survey_key_versions ADD COLUMN wrapped_linkage_key BYTEA NOT NULL, "
        "ADD CONSTRAINT ck_survey_key_versions_wrapped_linkage_key_len CHECK (octet_length(wrapped_linkage_key) > 0)"
    )
