"""Route parameters of on-demand routes (buffer and start deadline), plugged into
`rotas_service` through `hooks.TipoViagemHandler.validar_parametros_rota`.
"""

from typing import Any

from flask import current_app

from app.core.exceptions import ValidationError

PARAMETROS_SOB_DEMANDA = ("buffer_minutos", "prazo_inicio_minutos")


def validar_parametros_sob_demanda(data: dict, rota: Any) -> dict:
    """On create (rota=None) fills the missing parameters with the configured defaults."""
    if rota is not None:
        parametros = {}
        for campo in PARAMETROS_SOB_DEMANDA:
            if campo in data:
                parametros[campo] = data[campo]
        return parametros

    if data.get("horarios"):
        raise ValidationError("Rotas sob demanda não possuem grade de horários")
    buffer_minutos = data.get("buffer_minutos")
    if buffer_minutos is None:
        buffer_minutos = current_app.config["ROTA_BUFFER_MINUTOS_PADRAO"]
    prazo_inicio_minutos = data.get("prazo_inicio_minutos")
    if prazo_inicio_minutos is None:
        prazo_inicio_minutos = current_app.config["ROTA_PRAZO_INICIO_MINUTOS_PADRAO"]
    return {
        "buffer_minutos": buffer_minutos,
        "prazo_inicio_minutos": prazo_inicio_minutos,
    }


def recusar_parametros_sob_demanda(data: dict, rota: Any) -> dict:
    """Fixed routes: the on-demand parameters are refused (create ignores explicit nulls)."""
    for campo in PARAMETROS_SOB_DEMANDA:
        if rota is None:
            informado = data.get(campo) is not None
        else:
            informado = campo in data
        if informado:
            raise ValidationError("Parâmetros de buffer só se aplicam a rotas sob demanda")
    return {}
