"""Alembic environment configuration.

This module configures Alembic to work with Flask-SQLAlchemy and
automatically detect model changes for migration generation.
"""

import os
import sys
from logging.config import fileConfig

from alembic import context
from buska_core.plugins import discover_plugins
from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool

# Add the project root to path so we can import app modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Load environment variables
load_dotenv()

# Import models to ensure they're registered with SQLAlchemy metadata
from app.models.base import db
from app.models import (
    consentimento,
    convite,
    credencial_embarque,
    geo,
    grupo,
    notificacao,
    onibus,
    organizacao,
    password_reset,
    retencao_legal,
    rota,
    user,
    viagem,
)

# Alembic Config object
config = context.config

# Setup logging from alembic.ini
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Set target metadata for autogenerate support
target_metadata = db.metadata

# Client plugins ship their own Alembic lineage: each entry point in this group
# names a package that holds revision files (see docs/migrations.md).
PLUGIN_MIGRATIONS_GROUP = "mebuska.migrations"
plugin_migrations = discover_plugins(PLUGIN_MIGRATIONS_GROUP)

# The CLI builds the ScriptDirectory from alembic.ini before env.py runs, but it
# reads the version directories lazily, so adding them here still takes effect.
# If a future Alembic reads them earlier, fail instead of skipping plugin revisions.
if "_version_locations" in vars(context.script):
    raise RuntimeError("Alembic loaded revisions before env.py; plugin lineages would be skipped")
for package in plugin_migrations:
    context.script.version_locations.extend(package.__path__)


# ==========================================
# Exclusion filters for autogenerate
# ==========================================

# Tables the PostGIS extensions create; no model declares them, so without
# this `alembic check` would ask to drop them. spatial_ref_sys comes from
# postgis, topology and layer from postgis_topology (database/init.sql).
# apscheduler_jobs: the scheduler job store table, created with raw DDL in 9c4e1b7a2d58.
EXCLUDED_TABLES = {"spatial_ref_sys", "topology", "layer", "apscheduler_jobs"}

# Tables owned by client plugins: their lineages create them and the product has
# no model for them. projeto and parametros_operacao were created by product
# revisions and later moved to the ParqueTec plugin; the tables stay in the
# database. So did the ticket tables and the on-demand tables.
# A plugin migrations package lists its own tables in OWNED_TABLES.
PLUGIN_TABLES = {
    "projeto",
    "parametros_operacao",
    "politica_ticket",
    "saldo_ticket",
    "movimento_ticket",
    "solicitacao_viagem",
    "janela_disponibilidade",
}
for package in plugin_migrations:
    PLUGIN_TABLES.update(getattr(package, "OWNED_TABLES", ()))

# Columns of product tables owned by client plugins, as (table, column). These were
# created by product revisions and now belong to the ParqueTec plugin, which maps them
# on the product models; they stay in the database, with their server defaults.
# A plugin migrations package lists its own columns in OWNED_COLUMNS.
PLUGIN_COLUMNS = {
    ("viagem", "custo_tickets"),
    ("viagem", "buffer_fim"),
    ("viagem", "garantida"),
    ("viagem", "aviso_prazo_enviado"),
    ("rota", "buffer_minutos"),
    ("rota", "prazo_inicio_minutos"),
    ("horario_rota", "custo_tickets"),
    ("alunos_confirmados", "politica_ticket_id"),
    ("alunos_confirmados", "tickets_gastos"),
}
for package in plugin_migrations:
    PLUGIN_COLUMNS.update(getattr(package, "OWNED_COLUMNS", ()))

# ponto.geom is a GENERATED column added with raw SQL in the initial migration.
# The model leaves it out on purpose (the app writes latitude/longitude only),
# and SQLAlchemy cannot reflect the geometry type anyway.
# aluno.projeto_id (with its index) stays in the database with projeto.
EXCLUDED_COLUMNS = {
    "ponto": ["geom"],  # Generated column: ST_SetSRID(ST_MakePoint(...))
    "aluno": ["projeto_id"],
}

# GiST index on ponto.geom, excluded for the same reason as the column.
EXCLUDED_INDEXES = {"idx_ponto_geom", "ix_aluno_projeto_id"}


def include_object(object, name, type_, reflected, compare_to):
    """Filter out PostGIS system objects and plugin-owned objects from autogenerate."""
    if type_ == "table":
        if name in EXCLUDED_TABLES or name in PLUGIN_TABLES:
            return False

    if type_ == "foreign_key_constraint":
        if object.referred_table.name in PLUGIN_TABLES:
            return False

    if type_ == "column":
        table_name = object.table.name if hasattr(object, "table") else None
        if table_name in EXCLUDED_COLUMNS:
            if name in EXCLUDED_COLUMNS[table_name]:
                return False
        if (table_name, name) in PLUGIN_COLUMNS:
            return False

    if type_ == "index":
        if name in EXCLUDED_INDEXES:
            return False

    return True


def get_url():
    """Build database URL from environment variables."""
    return (
        f"postgresql+psycopg2://"
        f"{os.getenv('DB_USER', 'buska_user')}:"
        f"{os.getenv('DB_PASSWORD', 'buska_pass')}@"
        f"{os.getenv('DB_HOST', 'localhost')}:"
        f"{os.getenv('DB_PORT', '5432')}/"
        f"{os.getenv('DB_NAME', 'buska_db')}"
    )


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL and not an Engine,
    though an Engine is acceptable here as well. By skipping the Engine
    creation we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine and associate a
    connection with the context.
    """
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
