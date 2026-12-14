
"""add user phone number

Revision ID: e4ebb0257632
Revises: 6c9d28672acb
"""

from alembic import op
import sqlalchemy as sa


revision = 'e4ebb0257632'
down_revision = '6c9d28672acb'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('user') as batch_op:
        batch_op.add_column(
            sa.Column('phone', sa.String(length=20), nullable=True)
        )


def downgrade():
    with op.batch_alter_table('user') as batch_op:
        batch_op.drop_column('phone')
