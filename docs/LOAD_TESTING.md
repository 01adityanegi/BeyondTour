# Horizontal Scaling & Staging Load Testing

## 1. Vercel Serverless Scaling
BeyondTour relies on Vercel's built-in horizontal scaling and edge routing (`vercel.json` -> `api/index.py`). No custom load balancer is used.
- **Stateless runtime**: Sessions are signed cookies; rate limits, cache, and circuit breakers use Redis; feature flags and jobs live in PostgreSQL.
- **Database pooling**: `USE_EXTERNAL_POOLER=1` enables `NullPool` so concurrent Vercel functions share an external PgBouncer/Neon pooler without exhausting DB connections.

## 2. Running a Staging Load Test
Never run load tests against production. Run against your staging URL:

```bash
python scripts/load_test.py --base-url https://your-staging.vercel.app --concurrency 20 --requests 200
```

## 3. Common Bottlenecks & Mitigations
| Bottleneck | Signal | Mitigation |
| :--- | :--- | :--- |
| **Cold starts** | High p99 on first burst | Keep `requirements.txt` lean; use `/health/live` warmups if needed. |
| **DB connection exhaustion** | `too many connections` in `/health/ready` | Verify `USE_EXTERNAL_POOLER=1` (`NullPool`) and PgBouncer transaction mode. |
| **Slow external APIs** | Elevated p95 on `/plan` or weather | Bounded `(connect, read)` timeouts + Redis circuit breakers fall back to stubs. |
| **Cache misses on catalog** | High DB CPU on `/destinations` | Confirm `REDIS_URL` is set and healthy in staging. |
