"""rota.duracao_estimada_minutos: how long a trip of the route occupies driver and vehicle

Revision ID: ba0125ad81a2
Revises: 9c3e5a7b1d24
Create Date: 2026-12-15 12:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision: str = "ba0125ad81a2"
down_revision: Union[str, None] = "9c3e5a7b1d24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.add_column("rota", sa.Column("duracao_estimada_minutos", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_rota_duracao_estimada_minutos",
        "rota",
        "duracao_estimada_minutos BETWEEN 1 AND 1440",
    )


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_constraint("ck_rota_duracao_estimada_minutos", "rota", type_="check")
    op.drop_column("rota", "duracao_estimada_minutos")
