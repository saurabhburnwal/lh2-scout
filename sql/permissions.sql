-- Apply after scout/schema.sql with the migration owner on a dedicated database.
-- Set passwords privately (e.g. psql's \password). Neither login owns any object.
BEGIN;
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'scout_web') THEN
    CREATE ROLE scout_web LOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'scout_worker') THEN
    CREATE ROLE scout_worker LOGIN;
  END IF;
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO scout_web, scout_worker;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM scout_web, scout_worker;
GRANT SELECT ON runs, assessments, public_attempts, public_attempt_history, public_evidence, public_membership TO scout_web;
GRANT SELECT, INSERT, UPDATE ON runs, assessments, model_attempts, sheet_rows TO scout_worker;
GRANT SELECT, INSERT, UPDATE ON provider_health, sheet_snapshots TO scout_worker;
GRANT SELECT, INSERT ON collection_history, collection_archive TO scout_worker;
GRANT SELECT, INSERT, DELETE ON evidence TO scout_worker;
COMMIT;
