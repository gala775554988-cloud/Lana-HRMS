-- Provision the dedicated runtime login for Lana HR (owner-run, once).
--
-- Design: madar_app is NOLOGIN NOSUPERUSER NOBYPASSRLS and holds the
-- table/sequence grants (postgres_rls.install). The application must
-- NOT connect as the owner (BYPASSRLS) and must NOT connect as
-- madar_app directly (it cannot log in). It connects as this login,
-- which only inherits madar_app: no table ownership, no DDL, no
-- grants, RLS always applies.
--
-- Run as the migration/owner role AFTER the external migration:
--   MIGRATION_DATABASE_URL=<owner-url> python postgres_migrate.py init
-- Then, with the password supplied by the operator/secret manager
-- (never committed, never pasted into chat):
--   psql "$MIGRATION_DATABASE_URL" \
--     -v runtime_password="$RUNTIME_LOGIN_PASSWORD" \
--     -f deploy/postgres-runtime-login.sql
-- Put the resulting login URL (sslmode=verify-full) in the platform
-- DATABASE_URL for the Preview/official environment only.
--
-- Rotation: re-run this file with a new runtime_password, update the
-- platform DATABASE_URL, redeploy, then verify /readyz. The old
-- password stops working as soon as this file commits.

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lana_hr_runtime') THEN
    CREATE ROLE lana_hr_runtime LOGIN;
  END IF;
END $$;

-- Least privilege, re-asserted on every run (also the rotation path).
ALTER ROLE lana_hr_runtime
  LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  PASSWORD :'runtime_password';

-- Inherit only madar_app's DML grants; nothing else.
GRANT madar_app TO lana_hr_runtime;

-- The runtime must never create objects in public.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM lana_hr_runtime;

-- Verification (read-only): expect canlogin=t, bypassrls=f,
-- superuser=f, and membership in madar_app only.
SELECT rolname, rolcanlogin, rolsuper, rolbypassrls, rolcreatedb,
       rolcreaterole
FROM pg_roles WHERE rolname IN ('madar_app', 'lana_hr_runtime')
ORDER BY rolname;
SELECT member.rolname AS login, granted.rolname AS inherits
FROM pg_auth_members m
JOIN pg_roles member ON member.oid = m.member
JOIN pg_roles granted ON granted.oid = m.roleid
WHERE member.rolname = 'lana_hr_runtime';
