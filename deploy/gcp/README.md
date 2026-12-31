# RC57 — Google Cloud hosting package (not yet deployed)

Prepared 2026-12-15. Nothing here has been applied: no project, billing,
domain, or secret exists until the owner completes the inputs below.
Alternative single-host path remains `deploy/compose.enterprise.yaml`
(Caddy TLS + PostgreSQL + Prometheus/Grafana + systemd backup timer).

## Owner inputs required before any `--apply`

1. Google Cloud project with active billing (proposed `madar-hr-production`;
   billing/CNTXT was the known blocker) and region `me-central2` (Dammam).
2. A real domain the owner controls, plus DNS access for the records
   Cloud Run prints. Until then only the HTTPS `run.app` URL exists.
3. Secret values, added by the owner directly to Secret Manager (never in
   git, chat, or this package): database URL, MFA/bank/backup Fernet keys,
   data/audit keyrings, metrics token, backup operator username, Cloud SQL
   server CA, and the signed release-approval JSON that
   `production_guard.py` requires (independent security/legal reviews,
   HTTPS test and restore-drill references, source-manifest hash).
4. Decisions: monthly budget ceiling, backup retention period (bucket
   retention lock is irreversible once locked), HSTS includeSubDomains/
   preload (only after every subdomain is HTTPS), and whether the worker
   runs as an always-on service or a frequent `--automation-once` job.

## Execution order

1. `cp deploy/gcp/env.example /private/rc57.env`, fill it, source it.
2. `sh deploy/gcp/provision.sh` — dry-run; review every line.
3. `sh deploy/gcp/provision.sh --apply` — APIs, service accounts, secret
   containers, Cloud SQL (SSL enforced, automated backups + PITR, deletion
   protection), backup bucket (versioning + lifecycle, public access
   prevented), Artifact Registry.
4. Owner adds secret versions in Secret Manager.
5. Create DB users: `madar_migration` owns the schema; `madar_app` is the
   runtime login inheriting the NOBYPASSRLS `madar_app` role. Initialize
   schema/roles with the migration credential, apply
   `deploy/postgres-runtime-grants.sql`, set `MADAR_DB_AUTO_MIGRATE=0`.
   `DATABASE_URL` must use `sslmode=verify-full` and
   `sslrootcert=/run/madar/pg-ca.crt`. Verify the certificate hostname
   matches the connection host in staging first: `production_guard`
   rejects anything weaker, and the Cloud SQL Auth Proxy plaintext hop
   does not satisfy it without a guard change approved in RC58.
6. Build/push the image, replace placeholders in the three Cloud Run YAML
   files, deploy app + worker + backup job, map the custom domain, add DNS.
7. Cloud Scheduler hourly trigger for the backup job using the
   `madar-scheduler` service account with `roles/run.invoker` on that job.
8. Uptime check on `/readyz`, log-based alerts on 5xx and backup-job
   failure, budget alerts at 50/90/100%.
9. Restore drill with `scripts/rc57_restore_drill.py` against a fresh
   database; record evidence before any real data.

## Rollback

Cloud Run keeps prior revisions: shift traffic back with
`gcloud run services update-traffic`. Database: PITR restore to a new
instance or the encrypted scheduled backup imported into a fresh database
(never overwrite in place). Keep the previous image tag and backup until
the new revision passes `/readyz`, login, and audit verification.

## Acceptance gates (RC57 done only when all are evidenced)

- HTTPS on the real domain with managed certificate; HTTP redirects;
  HSTS present; session cookie `Secure; HttpOnly; SameSite=Strict`.
- Cloud SQL backups + PITR enabled; scheduled encrypted backup lands in
  the bucket hourly; a restore drill into a fresh database succeeds with
  row/RLS verification and recorded duration.
- Monitoring: uptime, 5xx, backup failure/staleness alerts firing in test.
- Budget alert configured; no secret values in git, logs, or env files.
