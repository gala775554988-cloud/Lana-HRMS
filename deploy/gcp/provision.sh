#!/bin/sh
# RC57 Google Cloud provisioning — idempotent, secret-free, dry-run by default.
# Nothing is created or billed unless you pass --apply AND every required
# input is filled. Secret VALUES are never read or printed here; the owner
# adds them to Secret Manager out of band (see README.md step 4).
set -eu
APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1
: "${PROJECT_ID:?set PROJECT_ID}" "${REGION:?set REGION}" \
  "${SQL_INSTANCE:?}" "${SQL_DATABASE:?}" "${SQL_TIER:?}" \
  "${BACKUP_BUCKET:?}" "${ARTIFACT_REPO:?}" "${IMAGE_TAG:?}" \
  "${APP_SERVICE:?}" "${WORKER_SERVICE:?}" "${BACKUP_JOB:?}" \
  "${APP_SA:?}" "${WORKER_SA:?}" "${BACKUP_SA:?}" "${SCHEDULER_SA:?}"
case "$PROJECT_ID$BACKUP_BUCKET" in *REPLACE_ME*)
  echo "Refusing: PROJECT_ID/BACKUP_BUCKET still contain REPLACE_ME" >&2; exit 2;; esac

run() {
  if [ "$APPLY" = 1 ]; then echo "+ $*"; "$@"; else echo "DRY-RUN: $*"; fi
}
exists() { [ "$APPLY" = 1 ] && "$@" >/dev/null 2>&1; }

echo "Project=$PROJECT_ID Region=$REGION Apply=$APPLY"
run gcloud config set project "$PROJECT_ID"
run gcloud services enable run.googleapis.com sqladmin.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com \
  artifactregistry.googleapis.com cloudscheduler.googleapis.com \
  monitoring.googleapis.com logging.googleapis.com

# Least-privilege service accounts (no keys are ever created).
for sa in "$APP_SA" "$WORKER_SA" "$BACKUP_SA" "$SCHEDULER_SA"; do
  exists gcloud iam service-accounts describe "$sa@$PROJECT_ID.iam.gserviceaccount.com" \
    || run gcloud iam service-accounts create "$sa" --display-name="MADAR $sa"
done

# Secret containers only; versions are added by the owner, never by script.
for secret in madar-database-url madar-mfa-key madar-bank-key madar-backup-key \
              madar-data-keys madar-data-active-key madar-audit-keys \
              madar-audit-active-key madar-metrics-token madar-backup-operator \
              madar-pg-ca madar-release-approval; do
  exists gcloud secrets describe "$secret" \
    || run gcloud secrets create "$secret" --replication-policy=user-managed \
         --locations="$REGION"
done
for sa in "$APP_SA" "$WORKER_SA" "$BACKUP_SA"; do
  run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$sa@$PROJECT_ID.iam.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor --condition=None
  run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$sa@$PROJECT_ID.iam.gserviceaccount.com" \
    --role=roles/cloudsql.client --condition=None
done

# Cloud SQL PostgreSQL: private posture, enforced SSL, automated backups + PITR.
if ! exists gcloud sql instances describe "$SQL_INSTANCE"; then
  run gcloud sql instances create "$SQL_INSTANCE" \
    --database-version=POSTGRES_16 --region="$REGION" --tier="$SQL_TIER" \
    --storage-auto-increase --backup-start-time=01:00 \
    --enable-point-in-time-recovery --retained-backups-count=35 \
    --retained-transaction-log-days=7 \
    --require-ssl --ssl-mode=ENCRYPTED_ONLY \
    --database-flags=password_encryption=scram-sha-256 \
    --deletion-protection
fi
exists gcloud sql databases describe "$SQL_DATABASE" --instance="$SQL_INSTANCE" \
  || run gcloud sql databases create "$SQL_DATABASE" --instance="$SQL_INSTANCE"
echo "NOTE: create DB users madar_migration (owner) and madar_app (runtime,"
echo "      NOBYPASSRLS) with passwords from Secret Manager; see README step 5."
echo "NOTE: DATABASE_URL must use sslmode=verify-full with the Cloud SQL server"
echo "      CA mounted at /run/madar/pg-ca.crt; verify hostname match in staging"
echo "      before production (production_guard rejects anything weaker)."

# Off-site backup bucket: versioning, lifecycle, uniform access, no public access.
exists gcloud storage buckets describe "gs://$BACKUP_BUCKET" \
  || run gcloud storage buckets create "gs://$BACKUP_BUCKET" \
       --location="$REGION" --uniform-bucket-level-access \
       --public-access-prevention
run gcloud storage buckets update "gs://$BACKUP_BUCKET" --versioning \
  --lifecycle-file="$(dirname "$0")/lifecycle.json"
run gcloud storage buckets add-iam-policy-binding "gs://$BACKUP_BUCKET" \
  --member="serviceAccount:$BACKUP_SA@$PROJECT_ID.iam.gserviceaccount.com" \
  --role=roles/storage.objectCreator
echo "NOTE: enable a bucket retention policy only after the owner approves the"
echo "      retention period; it cannot be shortened once locked."

exists gcloud artifacts repositories describe "$ARTIFACT_REPO" --location="$REGION" \
  || run gcloud artifacts repositories create "$ARTIFACT_REPO" \
       --repository-format=docker --location="$REGION"

IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$ARTIFACT_REPO/madar-hr:$IMAGE_TAG"
echo "Build and push the image before deploying services:"
echo "  gcloud builds submit --tag $IMAGE ."
echo "Deploy (after secrets have versions):"
echo "  gcloud run services replace deploy/gcp/cloudrun-app.yaml --region=$REGION"
echo "  gcloud run services replace deploy/gcp/cloudrun-worker.yaml --region=$REGION"
echo "  gcloud run jobs replace deploy/gcp/cloudrun-backup-job.yaml --region=$REGION"
echo "Replace __PROJECT__/__REGION__/__IMAGE__ placeholders in those YAML files first."
if [ -n "${DOMAIN:-}" ] && [ "$DOMAIN" != "REPLACE_ME" ]; then
  echo "Custom domain (managed certificate is issued automatically):"
  echo "  gcloud run domain-mappings create --service=$APP_SERVICE --domain=$DOMAIN --region=$REGION"
  echo "  Then add the DNS records gcloud prints; HTTPS is enforced by Cloud Run."
else
  echo "DOMAIN unset: skipping custom domain; the run.app URL is HTTPS-only."
fi
if [ "${MONTHLY_BUDGET:-0}" != "0" ]; then
  echo "Budget: create a $MONTHLY_BUDGET $BUDGET_CURRENCY budget with alerts at"
  echo "50/90/100% in Billing console (needs billing account admin)."
fi
echo "Done. Apply=$APPLY — no secret values were read, created, or printed."
