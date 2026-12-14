-- PostgreSQL. Run while workers are drained. Existing timestamp columns use UTC.
BEGIN;
ALTER TABLE match_jobs ADD COLUMN IF NOT EXISTS retry_at TIMESTAMP;
ALTER TABLE track_c_post_game_jobs ADD COLUMN IF NOT EXISTS retry_at TIMESTAMP;
ALTER TABLE track_c_post_game_jobs ADD COLUMN IF NOT EXISTS claim_token VARCHAR;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
               AND table_name = 'agent_harness_events' AND column_name = 'timestamp_ms' AND data_type = 'integer') THEN
        ALTER TABLE agent_harness_events ALTER COLUMN timestamp_ms TYPE BIGINT;
    END IF;
END $$;
COMMIT;
