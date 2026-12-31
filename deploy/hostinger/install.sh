#!/bin/sh
# MADAR HR V2 — Hostinger KVM VPS installer.
#
# Dry-run by default: prints every command without executing.
# Run for real with:  MADAR_DOMAIN=hr.example.com ./install.sh --apply
#
# Prerequisites (owner, once): KVM 2 VPS with Ubuntu, SSH key added in
# hPanel, DNS A record for MADAR_DOMAIN pointing at the VPS IP.
# This script never prints generated secrets and never overwrites .env.
set -eu
cd "$(dirname "$0")"

APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1
DOMAIN="${MADAR_DOMAIN:-}"

run() {
  if [ "$APPLY" = "1" ]; then
    echo "+ $*"
    "$@"
  else
    echo "dry-run: $*"
  fi
}

if [ -z "$DOMAIN" ]; then
  echo "Set MADAR_DOMAIN to your HTTPS hostname first, e.g.:" >&2
  echo "  MADAR_DOMAIN=hr.example.com ./install.sh --apply" >&2
  exit 2
fi

# 1) Docker (skip if already installed)
if command -v docker >/dev/null 2>&1; then
  echo "docker already installed: $(docker --version)"
else
  run sh -c 'curl -fsSL https://get.docker.com | sh'
fi

# 2) Firewall: SSH + HTTP/HTTPS only. Database/app ports stay internal.
if command -v ufw >/dev/null 2>&1; then
  run ufw allow OpenSSH
  run ufw allow 80/tcp
  run ufw allow 443/tcp
  run ufw --force enable
else
  echo "ufw not found; install it or configure the Hostinger firewall to allow only 22/80/443" >&2
fi

# 3) Secrets file (generated on-server, 0600, never printed, never replaced)
if [ -f .env ]; then
  echo ".env already exists; leaving it untouched"
elif [ "$APPLY" = "1" ]; then
  umask 077
  gen() { head -c 32 /dev/urandom | base64 | tr -d '\n/+=' | head -c 40; }
  # Fernet keys must be urlsafe-base64 32-byte values.
  fernet() { head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n'; }
  {
    echo "MADAR_DOMAIN=${DOMAIN}"
    echo "POSTGRES_PASSWORD=$(gen)"
    echo "MADAR_MFA_KEY=$(fernet)"
    echo "MADAR_BANK_KEY=$(fernet)"
    echo "MADAR_BACKUP_KEY=$(fernet)"
    echo "MADAR_SAAS_ENABLED=0"
    echo "BACKUP_RETENTION_DAYS=14"
  } > .env
  chmod 600 .env
  echo "generated .env (0600); back it up off-server securely"
else
  echo "dry-run: generate .env with random secrets (0600)"
fi

# 4) Build and start the stack
run docker compose build
run docker compose up -d

# 5) First admin (interactive password prompt; refuses repeat init)
echo "Next, create the first admin (you type the password; it is not stored in git):"
echo "  docker compose exec app python server.py --init admin"
echo "Then verify:  curl -fsS https://${DOMAIN}/healthz"
echo "Backups: daily pg_dump into the 'backups' volume; copy off-server regularly."
