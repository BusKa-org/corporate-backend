"""buska-core auth: password change columns on usuario, reset token stored as a hash,
and the scheduler's shared job store table

Revision ID: 9c4e1b7a2d58
Revises: 4e2b7c9d1a56
Create Date: 2026-12-05 12:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision: str = "9c4e1b7a2d58"
down_revision: Union[str, None] = "4e2b7c9d1a56"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.add_column(
        "usuario", sa.Column("senha_alterada_em", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "usuario",
        sa.Column("falhas_troca_senha", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "usuario",
        sa.Column("troca_senha_bloqueada_ate", sa.DateTime(timezone=True), nullable=True),
    )

    op.alter_column("password_reset_token", "token", new_column_name="token_hash")
    op.execute(
        "ALTER TABLE password_reset_token RENAME CONSTRAINT "
        "password_reset_token_token_key TO password_reset_token_token_hash_key"
    )
    # Pending links keep working: store the SHA-256 that buska_core.auth looks up.
    op.execute(
        "UPDATE password_reset_token "
        "SET token_hash = encode(sha256(convert_to(token_hash, 'UTF8')), 'hex')"
    )

    # APScheduler would create it on first start, but 4 API workers plus the scheduler
    # starting together race on that CREATE TABLE. Same DDL as SQLAlchemyJobStore.
    op.execute(
        "CREATE TABLE IF NOT EXISTS apscheduler_jobs ("
        "id VARCHAR(191) PRIMARY KEY, next_run_time DOUBLE PRECISION, job_state BYTEA NOT NULL)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_apscheduler_jobs_next_run_time "
        "ON apscheduler_jobs (next_run_time)"
    )


def downgrade() -> None:
    """Downgrade database schema."""
    op.execute("DROP TABLE IF EXISTS apscheduler_jobs")
    # A hash cannot be turned back into the token: pending links are dropped.
    op.execute("DELETE FROM password_reset_token")
    op.execute(
        "ALTER TABLE password_reset_token RENAME CONSTRAINT "
        "password_reset_token_token_hash_key TO password_reset_token_token_key"
    )
    op.alter_column("password_reset_token", "token_hash", new_column_name="token")

    op.drop_column("usuario", "troca_senha_bloqueada_ate")
    op.drop_column("usuario", "falhas_troca_senha")
    op.drop_column("usuario", "senha_alterada_em")
