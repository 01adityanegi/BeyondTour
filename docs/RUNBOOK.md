# BeyondTour Operations Runbook

## 1. Deployment & Backward-Compatible Migrations
1. **Expand-Contract Schema Rule**: Every Alembic migration (`migrations/versions/`) must be backward-compatible with the currently running code:
   - Add new columns as `nullable=True` or with a server default before deploying code that reads/writes them.
   - Never drop or rename columns in the same release that removes code references.
   - Always test `flask --app run:app db upgrade` and `flask --app run:app db downgrade` on staging first.
2. **Staged Deploy -> Smoke -> Promote**:
   - Trigger `.github/workflows/deploy.yml` (`vercel deploy --prebuilt --prod --skip-domain` -> `scripts/smoke_check.py` -> `vercel promote`).
3. **Edge Compression (Brotli)**:
   - Vercel's Edge Network automatically compresses HTTP responses with Brotli (`br`) and gzip when supported by the client. `vercel.json` sets `Vary: Accept-Encoding` and long CDN cache headers on `/static/(.*)`; do not add duplicate Python compression middleware on Vercel.

---

## 2. Rollback Procedure
- **Application Rollback**: If `.github/workflows/deploy.yml` fails post-promote, it runs `vercel rollback --yes` automatically. Manually, run:
  ```bash
  vercel rollback --yes --token="$VERCEL_TOKEN"
  ```
- **Database Rollback**: Because migrations are backward-compatible, old app code continues working. If a schema rollback is required:
  ```bash
  flask --app run:app db downgrade <previous_revision>
  ```

---

## 3. Backup & Restore
- **Automated Daily Backups**: `.github/workflows/scheduled-backup.yml` runs at `02:00 UTC` via `scripts/backup_and_encrypt.sh`.
- **Restore**: See [docs/STAGING_AND_BACKUPS.md](file:///Users/aadi/Desktop/Websites/BeyondTour/docs/STAGING_AND_BACKUPS.md) and run `scripts/restore_backup.sh`. Verify `/health/ready` returns `200`.

---

## 4. Secret & Key Rotation
1. **`SECRET_KEY`**: Rotate in Vercel Environment Variables. Note: rotating invalidates active user sessions and pending `itsdangerous` signed URLs (KYC doc links expire in 5 min, location shares in 4h).
2. **`WEBHOOK_SIGNING_SECRET` / `QSTASH_TOKEN`**: Update in Upstash QStash + Vercel simultaneously; monitor `/jobs/callback` `401` rate.
3. **`DATABASE_URL` / `REDIS_URL`**: Update in Neon/Supabase/Upstash, then update Vercel env vars and verify `/health/ready`.
4. **External APIs (`GEMINI_API_KEY`, `GOOGLE_MAPS_*`, `OPENWEATHERMAP_API_KEY`, `CLOUDINARY_URL`, `GOOGLE_CLIENT_SECRET`, `SENTRY_DSN`)**: Rotate in provider console, update Vercel env vars, and redeploy. Keep `GOOGLE_MAPS_BROWSER_KEY` HTTP-referrer restricted and `GOOGLE_MAPS_SERVER_KEY` IP/server-only.

---

## 5. Incident Response
1. **Check Health & SLOs**:
   - `GET /health/live` & `GET /health/ready` (DB + Redis reachability).
   - `GET /admin/metrics` (per-route `p95_ms`, `error_rate_pct`, `max_queue_delay_s`, `dead_letter_jobs`, and active `alerts`).
2. **Trace & Logs**: Search structured JSON logs by `request_id` or OpenTelemetry `trace_id` / `span_id`, and inspect Sentry (PII-scrubbed).
3. **Emergency Feature Flags**: Toggle risky features (`enable_ai_trip_planner`, `enable_google_oauth`, `enable_community_uploads`, `maintenance_mode`) immediately without redeploying via `POST /admin/feature-flags/<flag>/toggle` or `/admin/site-content`.
4. **Dead-Letter Jobs**: Inspect `BackgroundJob` rows with `status='dead_letter'` and replay via `retry_dead_letter_job(job_id)` once the downstream dependency recovers.
