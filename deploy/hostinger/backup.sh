#!/bin/sh
# Daily PostgreSQL logical backup loop for the Hostinger VPS stack.
# Dumps stay in the `backups` Docker volume; copy them off-server
# regularly (scp/rsync to another machine) — a backup on the same VPS
# does not survive VPS loss.
set -eu
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
mkdir -p /backups
while true; do
  STAMP="$(date +%Y%m%d-%H%M%S)"
  if pg_dump -h database -U madar -d madar -Fc -f "/backups/madar-${STAMP}.dump.tmp"; then
    mv "/backups/madar-${STAMP}.dump.tmp" "/backups/madar-${STAMP}.dump"
    echo "backup ok: madar-${STAMP}.dump"
  else
    echo "backup FAILED: ${STAMP}" >&2
    rm -f "/backups/madar-${STAMP}.dump.tmp"
  fi
  find /backups -name 'madar-*.dump' -mtime "+${RETENTION_DAYS}" -delete
  sleep 86400
done
