"""Plugin migration lineages: discovered from the mebuska.migrations entry points."""

from importlib.metadata import EntryPoint
from io import StringIO
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = "4e2b7c9d1a56"
DEMO_PLUGIN = EntryPoint(
    name="demo", value="tests.fixtures.demo_plugin_migrations", group="mebuska.migrations"
)


def _config(sql_buffer=None):
    return Config(str(ROOT / "alembic.ini"), output_buffer=sql_buffer, stdout=StringIO())


def _install(monkeypatch, entry_points):
    monkeypatch.setattr(
        "buska_core.plugins.entry_points",
        lambda group: entry_points if group == "mebuska.migrations" else [],
    )
    # env.py's fileConfig disables every existing logger and load_dotenv fills
    # os.environ; both would leak into the rest of the test session.
    monkeypatch.setattr("logging.config.fileConfig", lambda *args, **kwargs: None)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)


def _product_head():
    return ScriptDirectory.from_config(_config()).get_current_head()


def _offline_upgrade_sql(target):
    buffer = StringIO()
    # Offline mode cannot run the older revisions that read data, so start at the plugin's root.
    command.upgrade(_config(buffer), f"{PLUGIN_ROOT}:{target}", sql=True)
    return buffer.getvalue()


def test_upgrade_heads_applies_the_plugin_lineage(monkeypatch):
    _install(monkeypatch, [DEMO_PLUGIN])

    sql = _offline_upgrade_sql("heads")

    assert "CREATE TABLE demo_plugin_item" in sql
    assert f"version_num='{_product_head()}'" in sql


def test_product_alone_upgrades_with_head_and_heads(monkeypatch):
    _install(monkeypatch, [])

    sql = _offline_upgrade_sql("heads")

    assert "demo_plugin_item" not in sql
    assert f"version_num='{_product_head()}'" in sql
    assert sql == _offline_upgrade_sql("head")


def _include_object(monkeypatch, entry_points):
    """Run env.py and hand back the include_object filter it configured."""
    _install(monkeypatch, entry_points)
    config = _config()
    script = ScriptDirectory.from_config(config)
    captured = {}

    def capture(rev, context):
        captured["include_object"] = context.opts["include_object"]
        return []

    with EnvironmentContext(config, script, fn=capture, as_sql=True):
        script.run_env()
    return captured["include_object"]


def test_check_ignores_plugin_owned_objects(monkeypatch):
    include_object = _include_object(monkeypatch, [DEMO_PLUGIN])
    metadata = sa.MetaData()
    sa.Table("projeto", metadata, sa.Column("id", sa.Integer, primary_key=True))
    aluno = sa.Table(
        "aluno",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("projeto_id", sa.ForeignKey("projeto.id")),
    )
    [projeto_fk] = aluno.foreign_key_constraints

    for name in ("projeto", "parametros_operacao", "demo_plugin_item"):
        assert not include_object(sa.Table(name, metadata), name, "table", True, None)
    assert not include_object(
        projeto_fk, "aluno_projeto_id_fkey", "foreign_key_constraint", True, None
    )
    assert not include_object(aluno.c.projeto_id, "projeto_id", "column", True, None)
    assert include_object(aluno, "aluno", "table", True, None)
