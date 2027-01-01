# Changelog

## RC60 (functional completion, not deployed)

- Work sites as an independent entity with employee assignment/history and
  an attendance-device registry; punch files sync through the reviewed CSV
  import tagged with the device (no live device protocol claimed).
- Payroll final disbursement approval as a third independent step after
  draft and review, with frozen totals and audit; configurable absence
  deduction (off by default) itemized per employee from attendance and
  approved leave.
- Email/SMS/WhatsApp notification channels with Arabic templates, durable
  outbox and retry, behind a local test provider only (no network send).
- Internal, clearly labelled WPS/GOSI data-preparation exports with totals
  and SHA-256; not official Mudad/GOSI files. Schema v58 (158 tables) with
  RLS classification for the 11 new tables. Tests in
  `test_rc60_operations.py`. See `RC60_PROGRESS.md`.

## RC59 (commercial SaaS preparation, not deployed)

- Optional SaaS mode (`MADAR_SAAS_ENABLED=1`): plans with employee/branch/user
  limits and feature flags, per-organization subscriptions
  (trial/active/past_due/suspended/cancelled/expired) with grace periods and
  worker lifecycle transitions, server-calculated invoices in halalas with
  proration on plan change, manual bank-transfer payments confirmed by the
  platform operator, and a signed idempotent payment webhook abstraction.
  Seeded template plans are inactive at price 0 until the owner prices them;
  no live payment provider, card data, or invented sale prices. Self-service
  signup is closed by default. Organizations without a subscription and
  on-premise installs are unrestricted. Schema v57 (147 tables) with RLS
  classification for the 6 new saas_* tables; Arabic subscription/operator UI.
  Tests in `test_rc59_saas.py`.

## RC58 (security review, not deployed)

- Outbound SSRF/DNS guard (`egress_guard.py`) on integration webhooks and
  OIDC requests: hostname resolved once, every address must be globally
  routable (private/loopback/link-local/reserved/multicast/metadata
  rejected, mixed answers rejected wholly, DNS failure fails closed),
  and the TLS connection is pinned to a validated address with SNI and
  certificate verification on the original hostname, removing the DNS
  TOCTOU window. Private destinations only via exact-host
  `MADAR_EGRESS_ALLOW_PRIVATE_HOSTS` (empty default); production also
  requires `MADAR_EGRESS_PRIVATE_OWNER_APPROVED=1`. Regression tests in
  `test_rc58_egress.py` (mocked DNS).

## RC57 (preparation, not deployed)

- Google Cloud hosting package in `deploy/gcp/` (dry-run provisioning,
  Cloud Run app/worker/backup-job, Cloud SQL PITR, versioned backup
  bucket, Secret Manager only) plus restore-drill script and deployment
  guard tests. Local TLS and PostgreSQL backup/restore drills passed with
  synthetic data. No cloud resources created; HTTPS/external backup
  remain gated on owner billing, domain, and secrets.


## RC56 candidate (in progress, not production)

- Security headers on every response: `X-Frame-Options: DENY`, `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-origin` (in addition to the existing CSP/Referrer-Policy/Permissions-Policy), with regression tests asserting the headers and the absence of CORS allowances.
- Release identity advanced from RC55 to RC56 (UI labels, `ui_release`, observability release, OpenAPI version, package version `0.56.0-rc`, example image tag; CI candidate tag still `v0.55.0-rc.<run>`
  until the workflow file can be updated with workflows permission). No domain behavior, schema, or API contract change in this batch.
- Batch 2 (owner-approved): PostgreSQL RLS for all 141 tables (classification,
  `USING`/`WITH CHECK`, `NOBYPASSRLS` app role, transaction-local context; live
  PostgreSQL cross-tenant verification still required), session idle timeout
  (default 30 min, schema v56), mandatory MFA for admin/finance with enrolment-only
  sessions for existing users, `/api/state` section endpoints (legacy full state
  deprecated but retained), unified input validation on sensitive routes, and
  Dependabot bumps (cryptography 51.0.1, sqlglot 30.38.0, OpenTelemetry 1.46.1,
  prettier 3.10.2).
- Live RLS cross-tenant proof added (`test_postgres_rls_live.py`, 8 tests,
  run by the CI postgres job via `test_postgres_migration` import) and
  verified locally on real PostgreSQL 16.2: tenant isolation, WITH CHECK
  rejection, fail-closed no-context, user/system table scopes, and no
  context leak across commit/pool. The live run also exposed and fixed an
  `export_encrypted` transaction-ordering bug (SET TRANSACTION must precede
  any query). CI rerun still blocked by GitHub Actions billing.
- Full RC55 audit and the 25-point pre-publication security review are recorded in `RC56_PROGRESS.md`; production gates from RC54/RC55 remain unchanged.

## RC55 Enterprise UI/UX source candidate

- Original RTL/LTR enterprise shell, centralized tokens, self-hosted licensed typography/icons, grouped navigation, breadcrumbs, live role dashboards, search and notifications.
- Shared responsive record controls, saved preferences, scoped server employee pages/profiles/exports, retained financial reviews and approval bulk safety.
- Tenant-isolated company identity, validated PNGs/colors, opt-in public login branding, print/XLSX headers and immutable letterhead snapshots for new letter requests.
- Domain-appropriate organization tree, recruitment/task lanes, attendance/leave weeks, scored performance comparison and recorded-source-bound IT verification evidence.
- Preserved45 original routes/functions; added company identity/self-service routes; on-demand domain renderer loading; public-only gzip/ETag cache; additive migration55.
- Synthetic-only demo, actual desktop/mobile screenshots, Arabic/English guides, full schema/ERD refresh, browser/accessibility/visual/performance evidence and expanded CI. Production and independent certification gates remain separate.


RC54 infrastructure hardening: pinned source builds for PostgreSQL/Caddy/Prometheus/Grafana; verified go-jose RSA-bound backport with retained raw scan and scoped OpenVEX; isolated TLS/runtime-role/monitoring smoke drill; all-service CI scanning. New monitoring profile uses Prometheus and separate Grafana configuration storage; HR features retained. Independent production security review remains required.

## RC54 enterprise candidate (not production certified)

### Audited download transaction correction

- Main verification exposed a real SQLite read-to-write upgrade race during attachment download, despite successful PR tests. Protected downloads now acquire the writer before authorization reads and commit audit records before exposing file bytes.
- Two deterministic regressions reproduce the concurrency failure and a deferred audit-commit failure on the previous code; the corrected path must preserve access scope, exact bytes and durable audit without returning a file on commit failure.
- CI now publishes its run URL at startup, reports legacy verification separately, and requires that legacy status to succeed on the merged commit before creating the private candidate release.


- PostgreSQL 16, bounded pool, reference-derived tables/indexes/FKs, statement savepoints and separate runtime/migration identities.
- Exact-content SQLite import, nonempty rejection/dry-run, encrypted PostgreSQL recovery export, monetary/rollback/role tests.
- Argon2id with legacy upgrade, versioned tenant-bound AES-256-GCM attachments/private fields/bank values and operator rewrap.
- Keyed audit chains, runtime append-only grants, OIDC/PKCE/prelinked subjects, signed integration inbox/retry outbox, privacy workflows.
- Scheduled encrypted backups/checksums, guarded retention, restore drill, IT panel, Prometheus/OTLP and secret-free structured request groups.
- Removed 5000-query task-candidate N+1 pattern with scoped SQL/index; actual load measurements at 100/500/1000/5000 requested concurrency.
- Enterprise Compose, Linux/Windows-VM/cloud/hybrid/DR/security/API/schema documentation, CI and Dependabot/optional CodeQL configuration.
- Production, full 5000-user capacity, live IdP/government/bank links, independent reviews, encrypted infrastructure/HA/PITR/off-site/WAF and hosted repository protection remain gated.

## RC53

Preserved 205-file snapshot imported privately at 49c0ccb3329e17cf8d3f65ec3580e05824ca54e6 from local 1d5054194a59f496f825f3cfaa6fca90614a7f25. Original Git history remains in RC53 bundle. Prior local verification:551 unit,101 hardened-container,384 browser checks. No production certification was asserted.
