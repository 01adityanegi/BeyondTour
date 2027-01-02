"""add_ai_fields_to_verification_documents

Revision ID: 3284cc68e8a8
Revises: c4d5e6f7a8b9
Create Date: 2027-01-02 21:16:57.542176

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '3284cc68e8a8'
down_revision = 'c4d5e6f7a8b9'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('verification_documents', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ai_status', sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column('ai_confidence', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('ai_detected_type', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('ai_summary', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('ai_issues', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('ai_checked_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('verification_documents', schema=None) as batch_op:
        batch_op.drop_column('ai_checked_at')
        batch_op.drop_column('ai_issues')
        batch_op.drop_column('ai_summary')
        batch_op.drop_column('ai_detected_type')
        batch_op.drop_column('ai_confidence')
        batch_op.drop_column('ai_status')
