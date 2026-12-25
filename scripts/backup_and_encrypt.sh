#!/usr/bin/env bash
# Encrypted off-site backup for BeyondTour PostgreSQL database and uploaded files.
# Usage: DATABASE_URL=... BACKUP_PASSPHRASE=... ./scripts/backup_and_encrypt.sh [output_dir]
set -euo pipefail

OUT_DIR="${1:-./backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

: "${DATABASE_URL:?DATABASE_URL must be set}"
: "${BACKUP_PASSPHRASE:?BACKUP_PASSPHRASE must be set}"

mkdir -p "$OUT_DIR"

echo "[1/3] Dumping PostgreSQL database..."
pg_dump --format=custom --no-owner --no-acl "$DATABASE_URL" -f "$WORK_DIR/db.dump"

echo "[2/3] Archiving uploaded media & private KYC docs (if present)..."
mkdir -p "$WORK_DIR/uploads"
[ -d "app/static/uploads" ] && cp -R app/static/uploads "$WORK_DIR/uploads/static_uploads" || true
[ -d "instance/private_docs" ] && cp -R instance/private_docs "$WORK_DIR/uploads/private_docs" || true

tar -czf "$WORK_DIR/beyondtour_${TIMESTAMP}.tar.gz" -C "$WORK_DIR" db.dump uploads

echo "[3/3] Encrypting archive with AES-256-CBC (PBKDF2)..."
ENC_FILE="$OUT_DIR/beyondtour_${TIMESTAMP}.tar.gz.enc"
openssl enc -aes-256-cbc -salt -pbkdf2 -iter 100000 \
  -pass env:BACKUP_PASSPHRASE \
  -in "$WORK_DIR/beyondtour_${TIMESTAMP}.tar.gz" \
  -out "$ENC_FILE"

echo "Backup created: $ENC_FILE"
