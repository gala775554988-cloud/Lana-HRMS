-- Run as schema owner after schema initialization. Provision madar_app via a
-- secret manager/operator, never store its password here. Application startup
-- uses MADAR_DB_AUTO_MIGRATE=0, a separate migration account owns the schema.
GRANT USAGE ON SCHEMA public TO madar_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO madar_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO madar_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit, audit_proofs FROM madar_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
-- madar_app must not own schema/tables or have SUPERUSER, BYPASSRLS, or CREATEROLE.
