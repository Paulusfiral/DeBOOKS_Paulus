"""add donation tx_hash

Revision ID: 1f2e3d4c5b6a
Revises: 8b8296412714
Create Date: 2026-06-15 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '1f2e3d4c5b6a'
down_revision = '8b8296412714'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('donations', sa.Column('tx_hash', sa.String(length=255), nullable=True))


def downgrade():
    op.drop_column('donations', 'tx_hash')
