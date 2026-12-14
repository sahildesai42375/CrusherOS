"""add expense recycle bin tracking

Revision ID: 533c07fcba06
Revises: a9e9d88119cd
Create Date: 2026-12-14 12:08:40.992062
"""

from alembic import op
import sqlalchemy as sa


revision = '533c07fcba06'
down_revision = 'a9e9d88119cd'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('expense', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('deleted_at', sa.DateTime(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('deleted_by', sa.Integer(), nullable=True)
        )


def downgrade():
    with op.batch_alter_table('expense', schema=None) as batch_op:
        batch_op.drop_column('deleted_by')
        batch_op.drop_column('deleted_at')