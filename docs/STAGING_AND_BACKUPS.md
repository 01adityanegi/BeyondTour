# BeyondTour — Staging Environment & Backup/Restore Runbook

## 1. Staging Environment Setup (Free-Tier Friendly)
Create a dedicated Vercel Staging project/branch with **completely separate** credentials from production and **zero real user data**:

| Component | Free-Tier Recommendation | Environment Variable |
| :--- | :--- | :--- |
| **Database** | Neon or Supabase (separate staging DB/branch) | `DATABASE_URL` |
| **Redis** | Upstash Redis (free tier) | `REDIS_URL`, `RATELIMIT_STORAGE_URI` |
| **Media Storage** | Cloudinary (separate staging cloud/folder) | `CLOUDINARY_URL` |
| **Error Tracking** | Sentry Developer tier (environment: `staging`) | `SENTRY_DSN`, `SENTRY_ENVIRONMENT=staging` |
| **Health Checks** | Enforce Redis check in staging/prod | `HEALTH_REQUIRE_REDIS=1` |
| **External APIs** | Separate test keys for Google OAuth, Gemini, Maps, OpenWeatherMap | `GOOGLE_CLIENT_ID`, `GEMINI_API_KEY`, etc. |

Seed staging only with synthetic data (`app/seed_data.py`). Never copy production user PII or KYC documents into staging.

---

## 2. Automated Backups
BeyondTour uses a two-layer backup strategy:
1. **Provider Point-in-Time Recovery (PITR)**: Enable PITR in your PostgreSQL provider (Neon/Supabase) for rapid rollback to any recent timestamp.
2. **Scheduled Encrypted Off-Site Dump**: `.github/workflows/scheduled-backup.yml` runs daily at `02:00 UTC` via `scripts/backup_and_encrypt.sh`, dumping PostgreSQL (`pg_dump --format=custom`), bundling `app/static/uploads` and `instance/private_docs`, and encrypting with `AES-256-CBC` (`PBKDF2`).

Required GitHub Actions Secrets:
- `PROD_DATABASE_URL`: Read-only/backup connection string for production PostgreSQL.
- `BACKUP_PASSPHRASE`: Strong random passphrase stored in your password manager (never in Git).

---

## 3. Restore Procedure (Verified)
To restore an encrypted archive into a target database (always test on staging first):

```bash
chmod +x scripts/restore_backup.sh
DATABASE_URL="postgresql://..." BACKUP_PASSPHRASE="..." \
  ./scripts/restore_backup.sh backups/beyondtour_YYYYMMDDTHHMMSSZ.tar.gz.enc
```

Verify after restore:
1. `GET /health/ready` returns `200` with `{"status": "ok", "checks": {"database": "ok", "redis": "ok"}}`.
2. Row counts for `users`, `bookings`, `hotels`, and `verification_documents` match expectations.
