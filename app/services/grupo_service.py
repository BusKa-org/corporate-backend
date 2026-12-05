"""Passenger groups: the manager creates groups and controls who belongs to them."""

import re
from datetime import date
from typing import Any

from sqlalchemy import case, func

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.transaction import transactional
from app.models.base import db
from app.models.convite import Convite
from app.models.enum import StatusViagem, UserStatus
from app.models.grupo import Grupo, GrupoMembro, RegraEmailGrupo, convite_grupo, hoje
from app.models.user import Aluno, User
from app.models.viagem import AlunosConfirmados, Viagem
from app.services.user_service import _get_gestor_or_403
from app.utils import audit_logger, validate_email, validate_uuid

CAMPOS_DO_GRUPO = ("nome", "descricao", "data_inicio", "data_fim")
DOMINIO_VALIDO = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def _grupo_da_organizacao(gestor, grupo_id: str) -> Grupo:
    grupo = db.session.get(Grupo, validate_uuid(grupo_id, "Grupo"))
    if grupo is None or str(grupo.organizacao_id) != str(gestor.organizacao_id):
        raise NotFoundError("Grupo não encontrado")
    return grupo


def _tem_filhos(grupo: Grupo) -> bool:
    if grupo.id is None:
        return False
    with db.session.no_autoflush:
        filho = Grupo.query.filter(Grupo.grupo_pai_id == grupo.id).first()
    return filho is not None


def _pai_como_uuid(valor: str | None):
    if valor is None:
        return None
    return validate_uuid(valor, "Grupo pai")


def _validar_pai(grupo: Grupo) -> None:
    """One level only: the parent is a root group of the same organization; a parent has no parent."""
    if grupo.grupo_pai_id is None:
        return
    if grupo.grupo_pai_id == grupo.id:
        raise ValidationError("Um grupo não pode ser pai de si mesmo")

    # No autoflush: flushing the pending edit first turns a bad parent id into an FK error.
    with db.session.no_autoflush:
        pai = db.session.get(Grupo, grupo.grupo_pai_id)
    if pai is None or pai.organizacao_id != grupo.organizacao_id:
        raise ValidationError("Grupo pai inválido")
    if pai.grupo_pai_id is not None:
        raise ValidationError("O grupo pai precisa ser um grupo raiz")
    if _tem_filhos(grupo):
        raise ValidationError("Um grupo com subgrupos não pode ter pai")


def _validar_datas(data_inicio: date | None, data_fim: date | None) -> None:
    if data_inicio is not None and data_fim is not None and data_fim < data_inicio:
        raise ValidationError("A data de fim não pode ser anterior à data de início")


def _validar_nome_livre(grupo: Grupo) -> None:
    # No autoflush: otherwise a duplicate name surfaces as a generic IntegrityError.
    with db.session.no_autoflush:
        repetido = Grupo.query.filter(
            Grupo.organizacao_id == grupo.organizacao_id,
            Grupo.nome == grupo.nome,
            Grupo.id != grupo.id,
        ).first()
    if repetido is not None:
        raise ConflictError("Já existe um grupo com este nome", field="nome")


# ─── Groups ────────────────────────────────────────────────────────────────────


def criar_grupo(gestor_id: str, dados: dict[str, Any]) -> Grupo:
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem criar grupos", require_active=True
    )
    _validar_datas(dados.get("data_inicio"), dados.get("data_fim"))

    grupo = Grupo(
        organizacao_id=gestor.organizacao_id,
        grupo_pai_id=_pai_como_uuid(dados.get("grupo_pai_id")),
        nome=dados["nome"],
        descricao=dados.get("descricao"),
        data_inicio=dados.get("data_inicio"),
        data_fim=dados.get("data_fim"),
    )
    _validar_pai(grupo)
    _validar_nome_livre(grupo)

    with transactional():
        db.session.add(grupo)

    audit_logger.log_user_action(
        action="criar_grupo",
        user_id=gestor_id,
        resource_type="grupo",
        resource_id=str(grupo.id),
    )
    return grupo


def listar_grupos(gestor_id: str) -> list[Grupo]:
    gestor = _get_gestor_or_403(gestor_id, "Apenas gestores podem listar grupos")
    return Grupo.query.filter_by(organizacao_id=gestor.organizacao_id).order_by(Grupo.nome).all()


def atualizar_grupo(gestor_id: str, grupo_id: str, dados: dict[str, Any]) -> Grupo:
    """Updates only the fields sent. Sending `data_fim: null` reopens the group."""
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem editar grupos", require_active=True
    )
    grupo = _grupo_da_organizacao(gestor, grupo_id)

    with transactional():
        for campo in CAMPOS_DO_GRUPO:
            if campo in dados:
                setattr(grupo, campo, dados[campo])
        if "grupo_pai_id" in dados:
            grupo.grupo_pai_id = _pai_como_uuid(dados["grupo_pai_id"])
        _validar_datas(grupo.data_inicio, grupo.data_fim)
        _validar_pai(grupo)
        _validar_nome_livre(grupo)

    audit_logger.log_user_action(
        action="atualizar_grupo",
        user_id=gestor_id,
        resource_type="grupo",
        resource_id=str(grupo.id),
    )
    return grupo


def apagar_grupo(gestor_id: str, grupo_id: str) -> None:
    """Deletes the group and, by cascade, its membership history. Blocked if it has subgroups."""
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem apagar grupos", require_active=True
    )
    grupo = _grupo_da_organizacao(gestor, grupo_id)
    if _tem_filhos(grupo):
        raise ConflictError("Apague os subgrupos antes de apagar este grupo")

    with transactional():
        db.session.delete(grupo)

    audit_logger.log_user_action(
        action="apagar_grupo",
        user_id=gestor_id,
        resource_type="grupo",
        resource_id=grupo_id,
    )


# ─── Members ───────────────────────────────────────────────────────────────────


def _vinculo_aberto(grupo_id, usuario_id) -> GrupoMembro | None:
    return GrupoMembro.query.filter(
        GrupoMembro.grupo_id == grupo_id,
        GrupoMembro.usuario_id == usuario_id,
        GrupoMembro.data_fim.is_(None),
    ).first()


def adicionar_membro(gestor_id: str, grupo_id: str, usuario_id: str) -> GrupoMembro:
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem adicionar membros", require_active=True
    )
    grupo = _grupo_da_organizacao(gestor, grupo_id)
    if grupo.encerrado:
        raise ConflictError("O grupo está encerrado")

    aluno = db.session.get(Aluno, validate_uuid(usuario_id, "Passageiro"))
    organizacao_diferente = aluno is not None and aluno.organizacao_id != gestor.organizacao_id
    if aluno is None or organizacao_diferente or aluno.status == UserStatus.DELETED:
        raise NotFoundError("Passageiro não encontrado")

    if _vinculo_aberto(grupo.id, aluno.id) is not None:
        raise ConflictError("O passageiro já participa deste grupo")

    vinculo = GrupoMembro(grupo_id=grupo.id, usuario_id=aluno.id)
    with transactional():
        db.session.add(vinculo)

    audit_logger.log_user_action(
        action="adicionar_membro_grupo",
        user_id=gestor_id,
        resource_type="grupo",
        resource_id=str(grupo.id),
        details={"usuario_id": str(aluno.id)},
    )
    return vinculo


def remover_membro(gestor_id: str, grupo_id: str, usuario_id: str) -> None:
    """Closes the open membership. History is kept; rejoining creates a new one."""
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem remover membros", require_active=True
    )
    grupo = _grupo_da_organizacao(gestor, grupo_id)

    vinculo = _vinculo_aberto(grupo.id, validate_uuid(usuario_id, "Passageiro"))
    if vinculo is None:
        raise NotFoundError("O passageiro não participa deste grupo")

    with transactional():
        vinculo.data_fim = hoje()

    audit_logger.log_user_action(
        action="remover_membro_grupo",
        user_id=gestor_id,
        resource_type="grupo",
        resource_id=str(grupo.id),
        details={"usuario_id": usuario_id},
    )


def listar_membros(gestor_id: str, grupo_id: str) -> list[dict[str, Any]]:
    """Current and past memberships of the group and its subgroups, with trip counts."""
    gestor = _get_gestor_or_403(gestor_id, "Apenas gestores podem ver os membros")
    grupo = _grupo_da_organizacao(gestor, grupo_id)

    # A subgroup member also counts as a parent member.
    grupo_ids = [grupo.id]
    for filho in Grupo.query.filter(Grupo.grupo_pai_id == grupo.id).all():
        grupo_ids.append(filho.id)

    # A membership period ends at the earliest of: leaving, its group's end, today.
    dia = hoje()
    inicios: list[Any] = [
        GrupoMembro.data_inicio,
        func.coalesce(Grupo.data_inicio, GrupoMembro.data_inicio),
    ]
    fins: list[Any] = [
        func.coalesce(GrupoMembro.data_fim, dia),
        func.coalesce(Grupo.data_fim, dia),
        dia,
    ]
    # A subgroup membership counts for the parent only inside the parent's own period.
    if grupo.data_inicio is not None:
        inicios.append(grupo.data_inicio)
    if grupo.data_fim is not None:
        fins.append(grupo.data_fim)
    inicio_do_periodo = func.greatest(*inicios)
    fim_do_periodo = func.least(*fins)

    linhas = (
        db.session.query(
            GrupoMembro,
            Grupo,
            User.nome,
            func.count(case((Viagem.status != StatusViagem.CANCELADA, Viagem.id))),
            func.count(case((Viagem.status == StatusViagem.FINALIZADA, Viagem.id))),
            func.count(case((AlunosConfirmados.embarcou.is_(True), Viagem.id))),
        )
        .join(Grupo, Grupo.id == GrupoMembro.grupo_id)
        .join(User, User.id == GrupoMembro.usuario_id)
        .outerjoin(
            AlunosConfirmados,
            (AlunosConfirmados.aluno_id == GrupoMembro.usuario_id)
            & AlunosConfirmados.confirmacao.is_(True),
        )
        .outerjoin(
            Viagem,
            (Viagem.id == AlunosConfirmados.viagem_id)
            & (Viagem.data >= inicio_do_periodo)
            & (Viagem.data <= fim_do_periodo),
        )
        .filter(GrupoMembro.grupo_id.in_(grupo_ids))
        .group_by(GrupoMembro.id, Grupo.id, User.nome)
        .order_by(GrupoMembro.data_inicio.desc(), User.nome)
        .all()
    )

    membros: list[dict[str, Any]] = []
    for vinculo, grupo_do_vinculo, nome, confirmadas, finalizadas, com_presenca in linhas:
        membros.append(
            {
                "grupo_id": str(grupo_do_vinculo.id),
                "grupo_nome": grupo_do_vinculo.nome,
                "usuario_id": str(vinculo.usuario_id),
                "nome": nome,
                "data_inicio": vinculo.data_inicio,
                "data_fim": vinculo.data_fim,
                "atual": vinculo.data_fim is None and not grupo_do_vinculo.encerrado,
                "viagens_confirmadas": confirmadas,
                "viagens_finalizadas": finalizadas,
                "viagens_com_presenca": com_presenca,
            }
        )
    return membros


# ─── E-mail rules ──────────────────────────────────────────────────────────────


def _normalizar_dominio(texto: str) -> str:
    dominio = texto.strip().lower()
    if dominio.startswith("@"):
        dominio = dominio[1:]
    if len(dominio) > 255 or DOMINIO_VALIDO.match(dominio) is None:
        raise ValidationError("Domínio inválido. Exemplo: nubank.com")
    return dominio


def criar_regra_email(gestor_id: str, grupo_id: str, dados: dict[str, Any]) -> RegraEmailGrupo:
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem cadastrar regras de e-mail", require_active=True
    )
    grupo = _grupo_da_organizacao(gestor, grupo_id)
    dominio = _normalizar_dominio(dados["dominio"])

    repetida = RegraEmailGrupo.query.filter_by(grupo_id=grupo.id, dominio=dominio).first()
    if repetida is not None:
        raise ConflictError("Este domínio já está cadastrado no grupo", field="dominio")

    regra = RegraEmailGrupo(grupo_id=grupo.id, dominio=dominio)
    with transactional():
        db.session.add(regra)

    audit_logger.log_user_action(
        action="criar_regra_email_grupo",
        user_id=gestor_id,
        resource_type="grupo",
        resource_id=str(grupo.id),
        details={"dominio": dominio},
    )
    return regra


def listar_regras_email(gestor_id: str, grupo_id: str) -> list[RegraEmailGrupo]:
    gestor = _get_gestor_or_403(gestor_id, "Apenas gestores podem ver as regras de e-mail")
    grupo = _grupo_da_organizacao(gestor, grupo_id)
    return (
        RegraEmailGrupo.query.filter_by(grupo_id=grupo.id).order_by(RegraEmailGrupo.dominio).all()
    )


def apagar_regra_email(gestor_id: str, grupo_id: str, regra_id: str) -> None:
    gestor = _get_gestor_or_403(
        gestor_id, "Apenas gestores podem apagar regras de e-mail", require_active=True
    )
    grupo = _grupo_da_organizacao(gestor, grupo_id)

    regra = db.session.get(RegraEmailGrupo, validate_uuid(regra_id, "Regra"))
    if regra is None or regra.grupo_id != grupo.id:
        raise NotFoundError("Regra não encontrada")

    with transactional():
        db.session.delete(regra)

    audit_logger.log_user_action(
        action="apagar_regra_email_grupo",
        user_id=gestor_id,
        resource_type="grupo",
        resource_id=str(grupo.id),
        details={"dominio": regra.dominio},
    )


def sugerir_grupos(gestor_id: str, email: str) -> list[Grupo]:
    """Groups suggested for the e-mail, most specific domain first. Writes nothing.

    `ana@aluno.nubank.com` matches rules `aluno.nubank.com` and `nubank.com`. Ended groups
    are skipped, and a group matching both domains appears once.
    """
    gestor = _get_gestor_or_403(gestor_id, "Apenas gestores podem pedir sugestões de grupo")
    dominio = validate_email(email).split("@")[1]

    # Drop the leftmost label while a dot remains, so a bare TLD like "com" never matches.
    candidatos: list[str] = []
    rotulos = dominio.split(".")
    while len(rotulos) >= 2:
        candidatos.append(".".join(rotulos))
        rotulos = rotulos[1:]

    regras = (
        db.session.query(RegraEmailGrupo, Grupo)
        .join(Grupo, Grupo.id == RegraEmailGrupo.grupo_id)
        .filter(
            Grupo.organizacao_id == gestor.organizacao_id,
            RegraEmailGrupo.dominio.in_(candidatos),
        )
        .order_by(func.length(RegraEmailGrupo.dominio).desc(), Grupo.nome)
        .all()
    )

    sugeridos: list[Grupo] = []
    for _regra, grupo in regras:
        if grupo.encerrado or grupo in sugeridos:
            continue
        sugeridos.append(grupo)
    return sugeridos


# ─── Invitation ────────────────────────────────────────────────────────────────


def grupos_do_convite(valores: Any, organizacao_id) -> list[Grupo]:
    """Groups requested on an invitation. Each must belong to the organization and not be ended."""
    if valores is None:
        return []
    if not isinstance(valores, list):
        raise ValidationError("O campo grupo_ids deve ser uma lista")

    grupos: list[Grupo] = []
    for valor in valores:
        grupo = db.session.get(Grupo, validate_uuid(valor, "Grupo"))
        if grupo is None or str(grupo.organizacao_id) != str(organizacao_id):
            raise ValidationError("Grupo inválido")
        if grupo.encerrado:
            raise ValidationError(f"O grupo {grupo.nome} está encerrado")
        if grupo not in grupos:
            grupos.append(grupo)
    return grupos


def entrar_nos_grupos_do_convite(convite: Convite, aluno: Aluno) -> None:
    """Runs inside the transaction that completes the invitation. Groups ended meanwhile are skipped."""
    grupos = (
        Grupo.query.join(convite_grupo, convite_grupo.c.grupo_id == Grupo.id)
        .filter(convite_grupo.c.convite_id == convite.id)
        .all()
    )
    for grupo in grupos:
        if grupo.encerrado:
            continue
        db.session.add(GrupoMembro(grupo_id=grupo.id, usuario_id=aluno.id))
