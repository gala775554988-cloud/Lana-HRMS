# Lana HR on Vercel (official preview)

The Vercel server runs the same code as local/Docker behind a WSGI
`app` (`api/index.py` wrapping `server.Handler`). The Cloudflare
Pages frontend proxies `/api` to this server; Neon PostgreSQL holds
the data. `vercel.json` pins the Frankfurt region (`fra1`) next to
the Neon database (AWS eu-central-1).

Two explicit modes:

- **official** (`MADAR_ENV=official`, `MADAR_DEMO_MODE` unset/0):
  the real system shape — no demo badge, no seeding, no credential
  sync from env, MFA enforcement forced on, `DATABASE_URL`
  required. This is the Lana HR preview/production-candidate mode.
- **staging/demo** (`MADAR_ENV=staging`, `MADAR_DEMO_MODE=1`):
  synthetic trial only; seeds trial accounts and aligns the trial
  admin credentials from the platform env.

`MADAR_ENV=production` is still refused: official mode is not
certified production until the `production_guard` gates
(independent review attestation, key rings, storage proofs) are
met. They are never fabricated.

## Database roles (the important part)

Three distinct roles; never collapse them:

| Role | Login | Purpose |
|---|---|---|
| `neondb_owner` (migration/owner) | yes, BYPASSRLS | External migrations and grants only. Never in `DATABASE_URL`. |
| `madar_app` | **NOLOGIN**, NOBYPASSRLS | Holds table/sequence DML grants; RLS policies bind it. No password exists. |
| `lana_hr_runtime` | yes, NOBYPASSRLS | Dedicated runtime login inheriting **only** `madar_app`. This is the `DATABASE_URL` user. |

Cold start is **verify-only**: the entrypoint forces
`MADAR_DB_AUTO_MIGRATE=0`, and `postgres.verify_schema` checks the
schema version (reading the system-only `schema_migrations` under
the transaction-local system RLS context) plus the additive
tables/columns the runtime needs. It executes no DDL and no
grants, so the restricted login can start the app. If the schema
is missing or outdated, startup fails with `SchemaNotReady`
naming the found/required version and the external migration
step (logged as `schema_not_ready: ...`, answered 503) — it never
attempts DDL silently and never bypasses RLS.

### External migration (owner role, out of band)

```bash
# Existing database, additive v59-v63 step + verify:
MIGRATION_DATABASE_URL=<owner-url> python postgres_migrate.py
# Empty database, full schema + RLS install first:
MIGRATION_DATABASE_URL=<owner-url> python postgres_migrate.py init
```

### Provision / rotate the runtime login (owner role)

```bash
psql "$MIGRATION_DATABASE_URL" \
  -v runtime_password="$RUNTIME_LOGIN_PASSWORD" \
  -f deploy/postgres-runtime-login.sql
```

The password comes from the operator/secret manager, is never
committed and never pasted into chat. In the Neon console the
equivalent is: create role `lana_hr_runtime` (Roles UI sets its
password), then in SQL Editor run
`GRANT madar_app TO lana_hr_runtime;` plus the `ALTER ROLE ...
NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE` line from the
script, and confirm the verification queries at its end
(`rolcanlogin=t`, `rolbypassrls=f`, inherits `madar_app` only).
Rotation = re-run with a new password, update the platform
`DATABASE_URL`, redeploy, verify `/readyz`.

## Required environment variables (official)

Set in Vercel for the Preview environment (branch-scoped where
noted), never in Git:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Neon URL for **`lana_hr_runtime`** (not the owner), `sslmode=verify-full` |
| `MADAR_ENV` | `official` |
| `MADAR_OFFICIAL_SECRET` | random, >=16 chars (derives official keys) |
| `MADAR_DEMO_MODE` | unset or `0` (official refuses `1`) |
| `MADAR_REQUIRE_ADMIN_PASSWORD_CHANGE` | optional `1`: flag existing admin once for a forced strong-password change |

MFA enforcement is forced on in official mode regardless of
`MADAR_MFA_ENFORCEMENT`. The `MADAR_STAGING_ADMIN_*` variables are
ignored in official mode. Neon TLS: the entrypoint points libpq
at the bundled ISRG roots (`neon-ca.pem`, public certs only) via
`PGSSLROOTCERT`, keeping `sslmode=verify-full` intact.

Staging/demo instead requires `MADAR_ENV=staging`,
`MADAR_DEMO_MODE=1`, `MADAR_STAGING_SECRET` (>=16 chars),
`MADAR_STAGING_ADMIN_USERNAME`/`MADAR_STAGING_ADMIN_PASSWORD`
(trial only), and optionally `MADAR_TRIAL_ROLE_PASSWORD`. Schema
verification is verify-only there too.

## Health endpoints

- `/healthz` — liveness only, no DB probe.
- `/readyz` — readiness: DB reachable + schema at expected
  version (status only). `/health` adds the coarse snapshot.

## Explicit limits on Vercel serverless

- The background automation worker does not run: no scheduled
  notifications, integration delivery retries, or SaaS lifecycle
  transitions happen by themselves.
- Scheduled encrypted backups do not run; Neon point-in-time
  restore is the only backup until an external backup job exists.
- Each request opens its own database connection (pooled per warm
  instance); fine for the preview, revisit before scale.

## Before real production

Independent review attestation, domain + HTTPS verification,
external backups with a restore drill, real notification/payment
providers, a hosting decision for the worker, and the
`production_guard` gates. Until then this deployment is the
official-mode preview on synthetic data.
