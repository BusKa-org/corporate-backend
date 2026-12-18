"""demo plugin item

Revision ID: d3m0a1b2c3d4
Revises: 4e2b7c9d1a56
"""

import sqlalchemy as sa
from alembic import op

revision = "d3m0a1b2c3d4"
down_revision = "4e2b7c9d1a56"
branch_labels = ("demo",)
depends_on = None


def upgrade() -> None:
    op.create_table("demo_plugin_item", sa.Column("id", sa.Integer, primary_key=True))


def downgrade() -> None:
    op.drop_table("demo_plugin_item")
