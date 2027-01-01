-- Run as schema owner after schema initialization. madar_app is NOLOGIN
-- (no password exists); the application connects as the dedicated login
-- provisioned by deploy/postgres-runtime-login.sql, which inherits
-- madar_app only. Application startup is verify-only
-- (MADAR_DB_AUTO_MIGRATE=0, postgres.verify_schema); schema changes run
-- externally via postgres_migrate.py with the migration/owner role.
GRANT USAGE ON SCHEMA public TO madar_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO madar_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO madar_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit, audit_proofs FROM madar_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
-- madar_app must not own schema/tables or have SUPERUSER, BYPASSRLS, or CREATEROLE.
