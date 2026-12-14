
"""add WhatsApp notification preference

Revision ID: d46c3acd49c4
Revises: e4ebb0257632
"""

from alembic import op
import sqlalchemy as sa


revision = 'd46c3acd49c4'
down_revision = 'e4ebb0257632'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'user',
        sa.Column(
            'whatsapp_notifications',
            sa.Boolean(),
            nullable=False,
            server_default=sa.false()
        )
    )


def downgrade():
    op.drop_column('user', 'whatsapp_notifications')
