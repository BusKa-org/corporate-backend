"""On-demand operation parameters of the organization (RF-10, RF-11).

The product only reads them. By default every organization gets the Settings values
(OPERACAO_*_PADRAO); a client plugin that stores them per organization registers its own
provider with `registrar_provedor` (see docs/plugins.md).
"""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from flask import Flask, current_app

_EXTENSAO = "parametros_operacao_provedor"


@dataclass(frozen=True)
class ParametrosOperacao:
    minimo_alunos: int
    pausa_entre_viagens_minutos: int
    # shortcut: read by no rule yet, enforce once the gestor defines what lead time means
    # for on-demand trips.
    antecedencia_motorista_minutos: int


Provedor = Callable[[UUID], ParametrosOperacao]


def parametros_padrao(organizacao_id: UUID) -> ParametrosOperacao:
    """The Settings defaults, the same for every organization."""
    config = current_app.config
    return ParametrosOperacao(
        minimo_alunos=config["OPERACAO_MINIMO_ALUNOS_PADRAO"],
        pausa_entre_viagens_minutos=config["OPERACAO_PAUSA_ENTRE_VIAGENS_MINUTOS_PADRAO"],
        antecedencia_motorista_minutos=config["OPERACAO_ANTECEDENCIA_MOTORISTA_MINUTOS_PADRAO"],
    )


def registrar_provedor(app: Flask, provedor: Provedor) -> None:
    """Replace where this app reads the parameters from; called from a plugin's register()."""
    app.extensions[_EXTENSAO] = provedor


def parametros_da_organizacao(organizacao_id: UUID) -> ParametrosOperacao:
    provedor: Provedor = current_app.extensions.get(_EXTENSAO, parametros_padrao)
    return provedor(organizacao_id)
