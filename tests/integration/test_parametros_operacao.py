"""Operation parameters per organization, provided by a client plugin."""

from datetime import timedelta

import sqlalchemy as sa
from flask import request
from flask_restx import Namespace, Resource
from sqlalchemy.dialects.postgresql import UUID

from app import create_app
from app.models.base import db
from app.models.enum import StatusViagem, TipoViagem
from app.models.user import Motorista
from app.services import parametros_operacao_service
from app.services.viagens_service import disponibilidade_motorista
from tests.factories.viagem_factory import ViagemFactory

# The legacy table a client plugin maps; kept off db.metadata so create_all/drop_all ignore it.
_TABELA_DO_PLUGIN = sa.Table(
    "parametros_operacao",
    sa.MetaData(),
    sa.Column("organizacao_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("minimo_alunos", sa.Integer, nullable=False),
    sa.Column("pausa_entre_viagens_minutos", sa.Integer, nullable=False),
    sa.Column("antecedencia_motorista_minutos", sa.Integer, nullable=False),
)


def _plugin_acme(app, api):
    """Throwaway client plugin: stores the parameters per organization and provides them."""
    ns = Namespace("acme-parametros-operacao")

    @ns.route("/<uuid:organizacao_id>")
    class Parametros(Resource):
        def put(self, organizacao_id):
            db.session.execute(
                sa.insert(_TABELA_DO_PLUGIN).values(organizacao_id=organizacao_id, **request.json)
            )
            db.session.commit()
            return {}, 204

    api.add_namespace(ns, path="/v1/acme/parametros-operacao")

    def provedor(organizacao_id):
        linha = db.session.execute(
            sa.select(_TABELA_DO_PLUGIN).where(_TABELA_DO_PLUGIN.c.organizacao_id == organizacao_id)
        ).first()
        if linha is None:
            return parametros_operacao_service.parametros_padrao(organizacao_id)
        return parametros_operacao_service.ParametrosOperacao(
            minimo_alunos=linha.minimo_alunos,
            pausa_entre_viagens_minutos=linha.pausa_entre_viagens_minutos,
            antecedencia_motorista_minutos=linha.antecedencia_motorista_minutos,
        )

    parametros_operacao_service.registrar_provedor(app, provedor)


def test_sem_plugin_nao_ha_rota_e_valem_os_padroes_do_settings(app, gestor, organizacao):
    assert gestor.client.get("/v1/parametros-operacao").status_code == 404

    parametros = parametros_operacao_service.parametros_da_organizacao(organizacao.id)
    assert parametros.minimo_alunos == app.config["OPERACAO_MINIMO_ALUNOS_PADRAO"]
    assert parametros.pausa_entre_viagens_minutos == (
        app.config["OPERACAO_PAUSA_ENTRE_VIAGENS_MINUTOS_PADRAO"]
    )
    assert parametros.antecedencia_motorista_minutos == (
        app.config["OPERACAO_ANTECEDENCIA_MOTORISTA_MINUTOS_PADRAO"]
    )


def test_plugin_com_provedor_no_banco_define_os_parametros(_db, app, organizacao):
    _TABELA_DO_PLUGIN.create(_db.engine)
    try:
        config = {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": app.config["SQLALCHEMY_DATABASE_URI"],
            "JWT_SECRET_KEY": app.config["JWT_SECRET_KEY"],
            "RATELIMIT_ENABLED": False,
            "SCHEDULER_JOBSTORES": app.config["SCHEDULER_JOBSTORES"],
        }
        app_do_cliente = create_app(config_overrides=config, plugins=[_plugin_acme])
        resp = app_do_cliente.test_client().put(
            f"/v1/acme/parametros-operacao/{organizacao.id}",
            json={
                "minimo_alunos": 2,
                "pausa_entre_viagens_minutos": 7,
                "antecedencia_motorista_minutos": 3,
            },
        )
        assert resp.status_code == 204

        with app_do_cliente.app_context():
            parametros = parametros_operacao_service.parametros_da_organizacao(organizacao.id)
            assert parametros.minimo_alunos == 2
            assert parametros.pausa_entre_viagens_minutos == 7
            db.session.remove()
            db.engine.dispose()

        # The suite's app has no plugin: it still reads the Settings defaults.
        assert parametros_operacao_service.parametros_da_organizacao(
            organizacao.id
        ).minimo_alunos == (app.config["OPERACAO_MINIMO_ALUNOS_PADRAO"])
    finally:
        _db.session.rollback()
        _TABELA_DO_PLUGIN.drop(_db.engine)


def _finalizar(_db, motorista, rota, inicio):
    anterior = ViagemFactory(
        rota_id=rota.id,
        data=inicio.date(),
        status=StatusViagem.EM_ANDAMENTO,
        motorista_id=motorista.user.id,
        inicio_real=inicio,
    )
    _db.session.add(anterior)
    _db.session.commit()
    resp = motorista.client.put(f"/v1/viagens/{anterior.id}/acao", json={"acao": "FINALIZAR"})
    assert resp.status_code == 200, resp.get_json()


def test_pausa_nao_vale_apos_viagem_de_horario_fixo(
    _db, parametros_operacao, motorista, rota, relogio
):
    parametros_operacao(pausa=30)
    rota_fixa = rota
    assert rota_fixa.tipo == TipoViagem.FIXA
    _finalizar(_db, motorista, rota_fixa, relogio.agora - timedelta(minutes=30))

    m = _db.session.get(Motorista, motorista.user.id, populate_existing=True)
    assert m.descanso_ate is None
    proxima = ViagemFactory(
        rota_id=rota_fixa.id, data=relogio.agora.date(), motorista_id=motorista.user.id
    )
    _db.session.add(proxima)
    _db.session.commit()
    resp = motorista.client.put(f"/v1/viagens/{proxima.id}/acao", json={"acao": "INICIAR"})
    assert resp.status_code == 200, resp.get_json()


def test_descanso_legal_do_historico_mostra_mensagem_do_ctb(_db, app, motorista, rota, relogio):
    horas_max = app.config["MOTORISTA_HORAS_MAX_DIRECAO"]
    _db.session.add(
        ViagemFactory(
            rota_id=rota.id,
            data=relogio.agora.date(),
            status=StatusViagem.FINALIZADA,
            motorista_id=motorista.user.id,
            inicio_real=relogio.agora - timedelta(hours=horas_max),
            fim_real=relogio.agora,
        )
    )
    # Old history: nothing stored in descanso_ate; a shorter pause is pending.
    motorista.user.pausa_ate = relogio.agora + timedelta(minutes=5)
    _db.session.commit()

    pode, motivo, _ = disponibilidade_motorista(
        motorista.user, relogio.agora, considerar_pausa=True
    )
    assert pode is False
    assert "direção contínua" in motivo
