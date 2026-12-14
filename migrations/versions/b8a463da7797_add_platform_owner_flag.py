
"""add platform owner flag

Revision ID: b8a463da7797
Revises: fba89e0ffacc
Create Date: 2026-12-11 13:31:37.862205
"""

from alembic import op
import sqlalchemy as sa


revision = 'b8a463da7797'
down_revision = 'fba89e0ffacc'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'user',
        sa.Column(
            'is_platform_owner',
            sa.Boolean(),
            nullable=False,
            server_default=sa.false()
        )
    )


def downgrade():
    op.drop_column('user', 'is_platform_owner')
