-- Additive update from the current pre-endpoint session scaffold, PostgreSQL.
-- Review and apply explicitly; never run automatically during API startup.
BEGIN;
LOCK TABLE submission_sessions IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM submission_sessions) THEN
        RAISE EXCEPTION 'Existing sessions require an explicit credential/data migration; refusing to fabricate completion authority';
    END IF;
    IF EXISTS (SELECT 1 FROM survey_key_versions WHERE retired_at IS NULL) THEN
        RAISE EXCEPTION 'Retire or migrate pre-profile survey keys explicitly before enabling the frozen profile';
    END IF;
END
$$;

ALTER TABLE submission_sessions
    ADD COLUMN store_namespace text NOT NULL,
    ADD COLUMN completion_token_hash text NOT NULL UNIQUE,
    ADD COLUMN completion_revision bigint,
    ADD CONSTRAINT ck_submission_sessions_namespace_valid
        CHECK (store_namespace ~ '^[a-zA-Z0-9_-]{1,64}$'),
    ADD CONSTRAINT ck_submission_sessions_completion_hash_valid
        CHECK (completion_token_hash ~ '^[a-f0-9]{64}$'),
    ADD CONSTRAINT ck_submission_sessions_status_valid
        CHECK (session_status IN ('in_progress', 'completed', 'abandoned')),
    ADD CONSTRAINT ck_submission_sessions_expiry_valid CHECK (expires_at > started_at),
    ADD CONSTRAINT ck_submission_sessions_completion_revision_valid CHECK (completion_revision IS NULL OR completion_revision > 0),
    ADD CONSTRAINT ck_submission_sessions_completion_valid CHECK (
        (session_status = 'completed' AND completed_at IS NOT NULL AND completion_revision IS NOT NULL) OR
        (session_status <> 'completed' AND completed_at IS NULL AND completion_revision IS NULL)
    ),
    ADD CONSTRAINT ck_submission_sessions_completion_time_valid CHECK (completed_at IS NULL OR completed_at >= started_at);
COMMIT;
