"""Ticket balance math. Pure functions, no database: take the policy and the stored balance
and return the balance now. Refills never depend on a scheduled job.

ILIMITADO policies never reach this module; the caller handles them first.
"""

import math
from datetime import date, datetime, time, timedelta, timezone

from app.models.enum import JanelaCota, TipoPoliticaTicket

# shortcut: Fortaleza fixed at UTC-3 (no DST since 2019), switch to zoneinfo
# if the platform starts serving another time zone.
FUSO = timezone(timedelta(hours=-3))


def _dia_permitido(politica, instante: datetime) -> bool:
    dias = politica.recarga_dias_semana
    if dias is None:
        return True
    return instante.astimezone(FUSO).weekday() in dias


def _inicio_da_janela(politica, agora: datetime) -> datetime:
    local = agora.astimezone(FUSO)
    meia_noite = datetime.combine(local.date(), time.min, FUSO)

    if politica.janela == JanelaCota.DIA:
        return meia_noite
    if politica.janela == JanelaCota.SEMANA:
        return meia_noite - timedelta(days=local.weekday())
    if politica.janela == JanelaCota.MES:
        return meia_noite.replace(day=1)

    # HORAS: back-to-back windows counted from the anchor.
    janela = timedelta(hours=politica.janela_horas)
    if politica.vigencia_inicio is not None:
        dia_ancora: date = politica.vigencia_inicio
    else:
        dia_ancora = politica.created_at.astimezone(FUSO).date()
    ancora = datetime.combine(dia_ancora, time.min, FUSO)
    if agora <= ancora:
        return ancora
    janelas_passadas = (agora - ancora) // janela
    return ancora + janelas_passadas * janela


def _fim_da_janela(politica, inicio: datetime) -> datetime:
    if politica.janela == JanelaCota.DIA:
        return inicio + timedelta(days=1)
    if politica.janela == JanelaCota.SEMANA:
        return inicio + timedelta(days=7)
    if politica.janela == JanelaCota.MES:
        # Day 28 + 4 days always lands in the next month.
        proximo_mes = inicio.replace(day=28) + timedelta(days=4)
        return proximo_mes.replace(day=1)
    return inicio + timedelta(hours=politica.janela_horas)


def _recarregar(politica, quantidade: int, referencia_em: datetime, agora: datetime):
    teto = politica.teto
    quantidade = min(quantidade, teto)
    if politica.recarga_intervalo_minutos is None or politica.recarga_quantidade is None:
        return quantidade, referencia_em
    if politica.recarga_dias_semana is not None and len(politica.recarga_dias_semana) == 0:
        return quantidade, referencia_em
    if quantidade >= teto:
        # Full. The clock restarts when the first ticket is spent (the spender moves the reference).
        return quantidade, referencia_em

    intervalo = timedelta(minutes=politica.recarga_intervalo_minutos)
    passos = max((agora - referencia_em) // intervalo, 0)  # instants ref + k*intervalo <= agora
    faltam = -(-(teto - quantidade) // politica.recarga_quantidade)  # refills until full
    if politica.recarga_dias_semana is None:
        usados = min(passos, faltam)
        return (
            min(teto, quantidade + usados * politica.recarga_quantidade),
            referencia_em + usados * intervalo,
        )

    # The weekday pattern repeats every `periodo` steps: skip whole periods, walk the rest.
    periodo, permitidos = _periodo(politica, intervalo, referencia_em)
    pulos = passos // periodo
    if permitidos:
        pulos = min(pulos, (faltam - 1) // permitidos)
    referencia_em += pulos * periodo * intervalo
    quantidade += pulos * permitidos * politica.recarga_quantidade
    instante = referencia_em + intervalo
    while instante <= agora and quantidade < teto:
        if _dia_permitido(politica, instante):
            quantidade = min(teto, quantidade + politica.recarga_quantidade)
        referencia_em = instante
        instante = instante + intervalo
    return quantidade, referencia_em


def _periodo(politica, intervalo: timedelta, referencia_em: datetime) -> tuple[int, int]:
    """Steps until the weekday repeats (at most 10080) and how many land on an allowed day."""
    minutos = intervalo // timedelta(minutes=1)
    periodo = 10080 // math.gcd(minutos, 10080)
    permitidos = sum(
        _dia_permitido(politica, referencia_em + k * intervalo) for k in range(1, periodo + 1)
    )
    return periodo, permitidos


def calcular_saldo(politica, quantidade: int, referencia_em: datetime, agora: datetime):
    """Returns (quantidade, referencia_em) as of now. The caller saves the result."""
    if politica.tipo == TipoPoliticaTicket.COTA:
        inicio = _inicio_da_janela(politica, agora)
        if inicio <= agora and referencia_em < inicio:
            return politica.teto, inicio
        return min(quantidade, politica.teto), referencia_em
    return _recarregar(politica, quantidade, referencia_em, agora)


def proxima_recarga_em(politica, quantidade: int, referencia_em: datetime, agora: datetime):
    """When the balance grows again. None if already full or if it never refills.
    Takes the balance already computed by `calcular_saldo`."""
    if politica.tipo == TipoPoliticaTicket.COTA:
        if quantidade >= politica.teto:
            return None
        return _fim_da_janela(politica, _inicio_da_janela(politica, agora))

    sem_recarga = politica.recarga_intervalo_minutos is None or politica.recarga_quantidade is None
    if sem_recarga or quantidade >= politica.teto:
        return None
    if politica.recarga_dias_semana is not None and len(politica.recarga_dias_semana) == 0:
        return None

    intervalo = timedelta(minutes=politica.recarga_intervalo_minutos)
    # First instant ref + k*intervalo after agora.
    k = max((agora - referencia_em) // intervalo, 0) + 1
    instante = referencia_em + k * intervalo
    if politica.recarga_dias_semana is None:
        return instante
    periodo, permitidos = _periodo(politica, intervalo, referencia_em)
    if permitidos == 0:
        return None
    while not _dia_permitido(politica, instante):
        instante = instante + intervalo
    return instante
