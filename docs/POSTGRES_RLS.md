# PostgreSQL Row Level Security (RLS) Setup

## 1. Non-Owner Application Role
The application's PostgreSQL role **must not** own the tables or have `BYPASSRLS` / `SUPERUSER`. Run migrations as the schema owner (`beyondtour_owner`), and run the web app as `beyondtour_app`:

```sql
CREATE ROLE beyondtour_app WITH LOGIN PASSWORD 'CHANGE_ME_STRONG_PASSWORD'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

GRANT USAGE ON SCHEMA public TO beyondtour_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO beyondtour_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO beyondtour_app;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO beyondtour_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO beyondtour_app;
```

## 2. Per-Transaction Context
[app/rls.py](file:///Users/aadi/Desktop/Websites/BeyondTour/app/rls.py) hooks `db.session` `after_begin` and executes `set_config('app.current_user_id', :uid, true)` and `set_config('app.current_user_role', :role, true)` (transaction-local `SET LOCAL`) on every PostgreSQL transaction.

## 3. Protected Tables
`migrations/versions/f2a9c10b3e11_enable_postgresql_rls.py` enables and forces RLS on:
- `bookings`, `trips`, `wishlist`, `verification_documents`, `emergency_contacts`, `sos_alerts`
- `guide_messages`, `taxi_messages`
