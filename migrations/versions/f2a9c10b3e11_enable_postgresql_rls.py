"""Enable PostgreSQL Row Level Security (RLS) on user-owned tables.

Revision ID: f2a9c10b3e11
Revises: e6db467b124d
Create Date: 2026-12-25 21:08:00.000000
"""
from alembic import op

revision = 'f2a9c10b3e11'
down_revision = 'e6db467b124d'
branch_labels = None
depends_on = None

USER_ID_TABLES = (
    'bookings',
    'trips',
    'wishlist',
    'verification_documents',
    'emergency_contacts',
    'sos_alerts',
)

MESSAGE_TABLES = (
    'guide_messages',
    'taxi_messages',
)


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        return

    for table in USER_ID_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS {table}_rls_policy ON {table};")
        share_clause = (
            "OR user_id = NULLIF(current_setting('app.share_token', true), '')::integer"
            if table == 'sos_alerts'
            else ''
        )
        op.execute(
            f"""
            CREATE POLICY {table}_rls_policy ON {table}
            USING (
                current_setting('app.current_user_role', true) IN ('admin', 'tourism_board')
                OR user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
                {share_clause}
            )
            WITH CHECK (
                current_setting('app.current_user_role', true) IN ('admin', 'tourism_board')
                OR user_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            );
            """
        )

    for table in MESSAGE_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS {table}_rls_policy ON {table};")
        op.execute(
            f"""
            CREATE POLICY {table}_rls_policy ON {table}
            USING (
                current_setting('app.current_user_role', true) = 'admin'
                OR traveler_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
                OR sender_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            )
            WITH CHECK (
                current_setting('app.current_user_role', true) = 'admin'
                OR traveler_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
                OR sender_id = NULLIF(current_setting('app.current_user_id', true), '')::integer
            );
            """
        )


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        return

    for table in USER_ID_TABLES + MESSAGE_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_rls_policy ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
