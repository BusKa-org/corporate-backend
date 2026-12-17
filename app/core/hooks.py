"""Extension points the generic trip services call instead of client-specific code.

Modules that add a trip model or billing register here once, at app start
(`app.services.extensoes_paqtcpb.registrar`). With nothing registered, the generic
services keep working for fixed-route trips only. Callers always read these as
`hooks.<name>` at call time, so a test can swap one out.

Signals are blinker signals: receivers run in order, inside the caller's transaction,
and an exception in a receiver aborts the caller (used as a veto).
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from blinker import Namespace

_sinais = Namespace()

# Lifecycle signals.
# sender=viagem, alunos_notificados: set (receivers add who they notified), complemento_motivo: str.
# Sent by cancelar_viagem after the confirmed passengers were notified, before commit.
viagem_cancelada = _sinais.signal("viagem_cancelada")
# sender=viagem, agora: datetime. Sent when the trip turns FINALIZADA, before rest is computed.
viagem_finalizada = _sinais.signal("viagem_finalizada")
# sender=viagem, horario: HorarioRota. Sent when a trip is built from a timetable, before insert.
viagem_gerada = _sinais.signal("viagem_gerada")
# sender=aluno, viagens_travadas: dict[uuid, Viagem]. Sent when a passenger is deactivated or
# deleted, after every check passed and before future confirmations are withdrawn.
aluno_desativado = _sinais.signal("aluno_desativado")

# Billing signals.
# sender=aluno, viagem, horario, registro, agora. Raise to refuse the confirmation.
presenca_confirmada = _sinais.signal("presenca_confirmada")
# sender=registro (AlunosConfirmados), viagem, agora. The passenger withdrew one confirmation.
presenca_desmarcada = _sinais.signal("presenca_desmarcada")
# sender=viagem, agora. The trip was cancelled: every confirmed passenger gets refunded.
confirmados_dispensados = _sinais.signal("confirmados_dispensados")


@dataclass
class TipoViagemHandler:
    """Behaviour of one `Rota.tipo` that differs from a fixed-route trip. None = fixed behaviour."""

    # (user, rota, data, motorista_id) -> Viagem, replaces the fixed generation.
    gerar_viagem: Callable[[Any, Any, Any, Any], Any] | None = None
    # (viagem) -> None, raise to refuse attendance confirmation on this type.
    confirmar_presenca: Callable[[Any], None] | None = None
    # (viagem) -> None, extra driver rest after a started trip of this type ended.
    descanso_apos_viagem: Callable[[Any], None] | None = None
    # (data, rota or None on create) -> route column values to store. Raise to refuse the input.
    validar_parametros_rota: Callable[[dict, Any], dict] | None = None
    # False: routes of this type have no timetable (HorarioRota).
    tem_grade: bool = True


# Keyed by TipoViagem.
tipos_de_viagem: dict[Any, TipoViagemHandler] = {}

# (veiculo_id, dia: date, hora: time) -> None. Raise when the vehicle cannot run then.
checagens_de_veiculo: list[Callable[[Any, Any, Any], None]] = []

# (motorista_id) -> bool. True blocks disabling the driver ("reassign future work first").
compromissos_do_motorista: list[Callable[[Any], bool]] = []

# (aluno_id) -> list of trip ids, besides fixed confirmations, to lock before the passenger.
viagens_do_aluno: list[Callable[[Any], list[Any]]] = []

# StatusViagem values that also keep a vehicle busy, besides EM_ANDAMENTO.
estados_que_ocupam_veiculo: list[Any] = []

# StatusViagem values in which the driver counts as on the road, besides EM_ANDAMENTO.
estados_em_rota: list[Any] = []
