#!/usr/bin/env bash
# Decrypt and restore a BeyondTour backup archive into a target DATABASE_URL.
# Usage: DATABASE_URL=... BACKUP_PASSPHRASE=... ./scripts/restore_backup.sh <encrypted_file> [uploads_target_dir]
set -euo pipefail

ENC_FILE="${1:?Usage: restore_backup.sh <encrypted_file> [uploads_target_dir]}"
UPLOADS_DIR="${2:-.}"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

: "${DATABASE_URL:?DATABASE_URL must be set}"
: "${BACKUP_PASSPHRASE:?BACKUP_PASSPHRASE must be set}"

echo "[1/3] Decrypting backup archive..."
openssl enc -d -aes-256-cbc -pbkdf2 -iter 100000 \
  -pass env:BACKUP_PASSPHRASE \
  -in "$ENC_FILE" \
  -out "$WORK_DIR/backup.tar.gz"

echo "[2/3] Extracting archive..."
tar -xzf "$WORK_DIR/backup.tar.gz" -C "$WORK_DIR"

echo "[3/3] Restoring PostgreSQL database..."
pg_restore --clean --if-exists --no-owner --no-acl -d "$DATABASE_URL" "$WORK_DIR/db.dump"

if [ -d "$WORK_DIR/uploads/static_uploads" ]; then
  mkdir -p "$UPLOADS_DIR/app/static/uploads"
  cp -R "$WORK_DIR/uploads/static_uploads/." "$UPLOADS_DIR/app/static/uploads/"
fi
if [ -d "$WORK_DIR/uploads/private_docs" ]; then
  mkdir -p "$UPLOADS_DIR/instance/private_docs"
  cp -R "$WORK_DIR/uploads/private_docs/." "$UPLOADS_DIR/instance/private_docs/"
fi

echo "Restore completed successfully."
