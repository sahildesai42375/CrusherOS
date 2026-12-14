
"""add WhatsApp notification preference

Revision ID: d46c3acd49c4
Revises: e4ebb0257632
"""

from alembic import op


revision = 'd46c3acd49c4'
down_revision = 'e4ebb0257632'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE user "
        "ADD COLUMN whatsapp_notifications BOOLEAN "
        "NOT NULL DEFAULT 0"
    )


def downgrade():
    op.execute(
        "ALTER TABLE user "
        "DROP COLUMN whatsapp_notifications"
    )
