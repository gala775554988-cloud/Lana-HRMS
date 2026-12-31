# MADAR HR V2 on Vercel (staging trial)

Owner-directed staging deployment (2026-12-20). Synthetic data only.

## How it works

- `api/index.py` exposes a WSGI `app` that wraps the existing
  `server.Handler` logic unchanged; Docker/local runs are unaffected.
- `vercel.json` rewrites every path to the function and pins the
  Frankfurt region (`fra1`) next to the Neon Postgres database
  (AWS eu-central-1).
- The entrypoint refuses `MADAR_ENV=production` and requires
  `MADAR_DEMO_MODE=1`, exactly like `scripts/staging_start.py`.
  `production_guard` is not weakened.

## Required environment variables (set in Vercel, never in Git)

| Variable | Value |
|---|---|
| `DATABASE_URL` | Neon direct (non-pooled) URL with `sslmode=verify-full` |
| `MADAR_ENV` | `staging` |
| `MADAR_DEMO_MODE` | `1` |
| `MADAR_STAGING_SECRET` | random, >=16 chars (derives staging Fernet keys) |
| `MADAR_STAGING_ADMIN_USERNAME` | owner-chosen trial username |
| `MADAR_STAGING_ADMIN_PASSWORD` | owner-chosen trial password, >=6 chars (staging/demo only; production policy stays >=12) |
| `MADAR_MFA_ENFORCEMENT` | `off` for the synthetic trial only |
| `MADAR_SECURE_COOKIE` | `1` |

On cold start the entrypoint seeds the synthetic organisation if the
database is empty, or aligns the synthetic admin username/password with
`MADAR_STAGING_ADMIN_USERNAME`/`MADAR_STAGING_ADMIN_PASSWORD`
(renaming the same account in place and revoking its old sessions)
when the owner rotates them in the platform environment. Schema migrations run
out-of-band; with `DATABASE_URL` set the entrypoint defaults
`MADAR_DB_AUTO_MIGRATE=0` and verifies the current schema version.


- Neon TLS: Vercel's sandbox has no `~/.postgresql/root.crt` and its
  system roots do not verify Neon's Let's Encrypt chain, so the
  entrypoint points libpq at the bundled ISRG roots (`neon-ca.pem`,
  public certs only) via `PGSSLROOTCERT`, keeping
  `sslmode=verify-full` intact. Verified live 2026-12-21.

## Explicit limits on Vercel serverless

- The background automation worker (`--automation-worker`) does not run:
  no scheduled notifications, integration delivery retries, or SaaS
  lifecycle transitions happen by themselves.
- Scheduled encrypted backups do not run; Neon point-in-time restore is
  the only backup on this trial.
- Each request opens its own database connection; fine for a trial,
  not a production connection strategy.
- GitHub Actions CI remains blocked by account billing; this deployment
  relies on local test evidence, not green CI.

## Before real production

Real production still requires the production gates: independent review
attestation, domain + HTTPS verification, external backups with a
restore drill, MFA enforced, real notification/payment providers, and
a hosting decision for the worker (Docker host or scheduled jobs).
This Vercel deployment is a staging trial with synthetic data only.

## Official mode (2026-12-22)

`MADAR_ENV=official` with `MADAR_DEMO_MODE` unset/0 switches the same
entrypoint to the official system: no demo badge/banner, no seeding of
trial accounts/employees, no admin credential sync from env (the
`MADAR_STAGING_ADMIN_*` variables are ignored), MFA enforcement forced
on, and `DATABASE_URL` required. Setting
`MADAR_REQUIRE_ADMIN_PASSWORD_CHANGE=1` flags the existing admin once
(audit-marked) for a forced strong-password change (>=12) at next
login; the restricted session can only change the password (with MFA
code) or log out. New user accounts and operator resets are likewise
flagged `must_change_password` (schema v59, additive column applied
idempotently at cold start).

Official mode is **not** certified production: `MADAR_ENV=production`
is still refused because the `production_guard` independent-review
attestation, key rings and storage-encryption proof are not in place
and are never fabricated. Worker/scheduled-backup limits above still
apply.
