"""Removing a vehicle or driver while a request holds the route that references it.

The request locks the route, then the vehicle/driver. The removal must take the
route first too, or the two wait on each other and Postgres aborts one.

No threads: the main session holds the lock and a second session runs the call
with a short lock_timeout, so the statement it times out on shows which lock it waits for.
"""

import pytest
from psycopg2.errors import LockNotAvailable
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError

from app.core.exceptions import AppError, NotFoundError
from app.models.base import db
from app.models.onibus import Onibus
from app.models.rota import Rota
from app.services import onibus_service, rotas_service, user_service
from tests.factories.rota_factory import RotaFactory

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]


def _sql_que_esperou(app, chamada) -> str:
    """Run the call in its own session with a short lock_timeout; return the SQL that timed out."""
    with app.app_context():
        db.session.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(AppError) as erro:
            chamada()
    # The services wrap the database error in an AppError without `from`.
    causa = erro.value.__context__
    assert isinstance(causa, OperationalError), causa
    assert isinstance(causa.orig, LockNotAvailable), causa
    return causa.statement


def test_remover_veiculo_enquanto_a_rota_esta_travada(app, _db, gestor, rota, onibus):
    gestor_id, onibus_id, rota_id = str(gestor.user.id), str(onibus.id), rota.id

    def remover() -> None:
        onibus_service.delete_onibus(gestor_id, onibus_id)

    assert rotas_service.travar_rota(rota_id)
    # Waiting inside DELETE FROM onibus would mean the vehicle row is taken before the route.
    assert _sql_que_esperou(app, remover).startswith("SELECT rota.id")
    _db.session.rollback()

    remover()
    _db.session.expire_all()
    assert _db.session.get(Rota, rota_id).veiculo_padrao_id is None


def test_remover_motorista_enquanto_a_rota_esta_travada(app, _db, gestor, rota, motorista):
    gestor_id, motorista_id, rota_id = str(gestor.user.id), str(motorista.user.id), rota.id

    def remover() -> None:
        user_service.delete_motorista(gestor_id, motorista_id)

    assert rotas_service.travar_rota(rota_id)
    assert _sql_que_esperou(app, remover).startswith("SELECT rota.id")
    _db.session.rollback()

    remover()
    _db.session.expire_all()
    assert _db.session.get(Rota, rota_id).motorista_padrao_id is None


def test_apontar_rota_para_veiculo_sendo_removido_responde_404(
    app, _db, gestor, organizacao, onibus
):
    """update_rota waits on the vehicle row of an in-flight removal, then gets a 404, not a 500."""
    outra_rota = RotaFactory(
        organizacao_id=organizacao.id, motorista_padrao_id=None, veiculo_padrao_id=None
    )
    _db.session.add(outra_rota)
    _db.session.commit()
    gestor_id, onibus_id, rota_id = str(gestor.user.id), onibus.id, outra_rota.id

    def reatribuir() -> None:
        rotas_service.update_rota(gestor_id, str(rota_id), {"veiculo_padrao_id": str(onibus_id)})

    # What delete_onibus runs, left open.
    _db.session.execute(delete(Onibus).where(Onibus.id == onibus_id))
    assert _sql_que_esperou(app, reatribuir).startswith("SELECT onibus.id")
    _db.session.commit()

    with pytest.raises(NotFoundError):
        reatribuir()
    _db.session.expire_all()
    assert _db.session.get(Rota, rota_id).veiculo_padrao_id is None
