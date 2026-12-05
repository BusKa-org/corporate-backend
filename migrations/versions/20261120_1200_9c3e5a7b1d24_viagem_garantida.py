"""viagem.garantida: on-demand trip created by the gestor

Revision ID: 9c3e5a7b1d24
Revises: 4e2b7c9d1a56
Create Date: 2026-11-20 12:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision: str = "9c3e5a7b1d24"
down_revision: Union[str, None] = "4e2b7c9d1a56"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.add_column(
        "viagem",
        sa.Column("garantida", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_column("viagem", "garantida")
