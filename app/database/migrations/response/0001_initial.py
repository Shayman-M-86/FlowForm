"""Initial response schema, frozen for PostgreSQL. Never regenerate this revision."""

from alembic import op

revision = "response_0001"
down_revision = None
branch_labels = None
depends_on = None

STATEMENTS = (
    "CREATE TABLE encrypted_responses (\n\tresponse_locator BYTEA NOT NULL, \n\tprotocol_version SMALLINT NOT NULL, \n\trevision BIGINT NOT NULL, \n\tencrypted_payload BYTEA NOT NULL, \n\tPRIMARY KEY (response_locator), \n\tCONSTRAINT ck_encrypted_responses_response_locator_len CHECK (octet_length(response_locator) = 32), \n\tCONSTRAINT ck_encrypted_responses_protocol_version_valid CHECK (protocol_version > 0), \n\tCONSTRAINT ck_encrypted_responses_revision_valid CHECK (revision > 0), \n\tCONSTRAINT ck_encrypted_responses_encrypted_payload_len CHECK (octet_length(encrypted_payload) > 0)\n)",
)
TABLES = ("encrypted_responses",)


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


# flowcheck: ignore[FF-R8-001] Alembic invokes revision callbacks by name
def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE {table} CASCADE")
