"""Add performance indexes for filters, sorts, and foreign keys.

Revision ID: a1b2c3d4e5f6
Revises: f2a9c10b3e11
Create Date: 2026-12-25 21:18:00.000000
"""
from alembic import op

revision = 'a1b2c3d4e5f6'
down_revision = 'f2a9c10b3e11'
branch_labels = None
depends_on = None

INDEXES = [
    ('ix_destinations_district_featured', 'destinations', ['district', 'featured']),
    ('ix_destinations_region_category', 'destinations', ['region', 'category']),
    ('ix_culture_type_month', 'culture_entries', ['entry_type', 'month_number']),
    ('ix_culture_region_district', 'culture_entries', ['region', 'district']),
    ('ix_hotels_status_district_price', 'hotels', ['status', 'district', 'price_min']),
    ('ix_hotels_owner_id', 'hotels', ['owner_id']),
    ('ix_guides_status_district_rating', 'guides', ['status', 'district', 'rating']),
    ('ix_guides_user_id', 'guides', ['user_id']),
    ('ix_trips_user_created', 'trips', ['user_id', 'created_at']),
    ('ix_reviews_target_created', 'reviews', ['target_type', 'target_id', 'created_at']),
    ('ix_wishlist_user_target', 'wishlist', ['user_id', 'target_type', 'target_id']),
    ('ix_community_district_created', 'community_posts', ['district_tag', 'created_at']),
    ('ix_community_user_created', 'community_posts', ['user_id', 'created_at']),
    ('ix_community_flagged_created', 'community_posts', ['is_flagged', 'created_at']),
    ('ix_bookings_target_status_created', 'bookings', ['target_type', 'target_id', 'status', 'created_at']),
    ('ix_bookings_user_created', 'bookings', ['user_id', 'created_at']),
    ('ix_taxi_status_district_verified', 'taxi_drivers', ['status', 'district', 'verified']),
]


def upgrade():
    for name, table, cols in INDEXES:
        op.create_index(name, table, cols, unique=False)


def downgrade():
    for name, table, _cols in reversed(INDEXES):
        op.drop_index(name, table_name=table)
