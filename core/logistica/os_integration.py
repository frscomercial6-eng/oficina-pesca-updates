# -*- coding: utf-8 -*-
"""Orquestração segura da FRS Logística para Ordens de Serviço."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any, Callable

import config
from config import get_logger
from core.financeiro.calculos import OSCalculator
from core.logistica.acesso import LicencaLogisticaInativa, pode_acessar_logistica
from core.logistica.credentials import credencial_disponivel, resolver_oficina_id
from core.logistica.frete import cancelar_envio, cotar_fretes, criar_etiqueta, rastrear_envio
from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.os_read import obter_os_para_logistica
from core.logistica.providers.base import ErroProvedor, ErroProvedorLocal
from core.logistica.repository import (
    atualizar_envio,
    atualizar_operacao_logistica,
    atualizar_status_envio,
    avancar_operacao_logistica,
    criar_envio,
    criar_operacao_logistica,
    listar_operacoes_logisticas,
    obter_operacao_logistica,
    registrar_evento,
    verificar_envio_externo_livre,
    verificar_operacao_externa_livre,
    vincular_operacao_a_os,
)
from core.logistica.service import (
    OPERACAO_CANCELADO,
    OPERACAO_CARTA_CRIADA,
    OPERACAO_CARTA_INICIADA,
    OPERACAO_CARTA_DESCONHECIDA,
    OPERACAO_CHECKOUT_INICIADO,
    OPERACAO_COTADO,
    OPERACAO_ETIQUETA_GERADA,
    OPERACAO_FALHA,
    OPERACAO_PAGO,
    OPERACAO_PENDENTE_CONCILIACAO,
    OPERACAO_RASCUNHO,
    normalizar_volumes,
    serializar_volumes,
)

logger = get_logger()

SOURCE_TYPE_OS = "OS"
_ESTADOS_INATIVOS = frozenset({OPERACAO_FALHA, OPERACAO_CANCELADO})
_ESTADOS_RECUPERAVEIS = frozenset(
    {
        OPERACAO_CARTA_INICIADA,
        "CARTA_CRIADA",
        "CHECKOUT_INICIADO",
        "CHECKOUT_DESCONHECIDO",
        OPERACAO_PAGO,
        OPERACAO_ETIQUETA_GERADA,
        OPERACAO_PENDENTE_CONCILIACAO,
    }
)


class ErroLogisticaOS(RuntimeError):
    """Erro operacional da integração entre Logística e O.S."""


class OperacaoPendenteConciliacao(ErroLogisticaOS):
    """A contratação externa ficou incerta e não pode ser repetida."""

    def __init__(self, mensagem: str, operation_id: str):
        super().__init__(mensagem)
        self.operation_id = operation_id


class FalhaPersistirPendencia(ErroLogisticaOS):
    """A pendência externa não pôde ser confirmada no banco local."""

    def __init__(self, operation_id: str, causa: BaseException):
        super().__init__(
            "O resultado externo é incerto, mas a pendência não pôde ser "
            "registrada localmente. Não tente nova contratação; revise o log "
            "e a operação antes de continuar."
        )
        self.operation_id = operation_id
        self.causa = causa


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json(valor: Any, tipo: type) -> Any:
    if isinstance(valor, tipo):
        return valor
    if valor in (None, ""):
        return tipo()
    try:
        convertido = json.loads(str(valor))
    except (TypeError, ValueError):
        return tipo()
    return convertido if isinstance(convertido, tipo) else tipo()


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _normalizar_os_id(os_id: Any) -> int:
    if isinstance(os_id, bool):
        raise ErroLogisticaOS("Identificador de O.S. inválido.")
    if isinstance(os_id, int):
        valor = os_id
    elif (
        isinstance(os_id, str)
        and os_id
        and os_id == os_id.strip()
        and os_id.isdigit()
    ):
        valor = int(os_id)
    else:
        raise ErroLogisticaOS("Identificador de O.S. inválido.")
    if valor <= 0:
        raise ErroLogisticaOS("Identificador de O.S. inválido.")
    return valor


def validar_acesso_logistica_os(role: str) -> None:
    """Aplica no serviço a mesma política fail-closed da janela principal."""
    if not pode_acessar_logistica(role):
        raise LicencaLogisticaInativa()


def validar_ajuste_valor_repassado_os(
    role: str, valor_anterior: Any, valor_novo: Any, justificativa: str = ""
) -> tuple[float, str]:
    """Valida no serviço alteração do frete cobrado do cliente."""
    validar_acesso_logistica_os(role)
    try:
        anterior = float(valor_anterior or 0)
        novo = float(valor_novo)
    except (TypeError, ValueError):
        raise ErroLogisticaOS("Valor repassado ao cliente inválido.")
    if novo < 0:
        raise ErroLogisticaOS("O valor repassado não pode ser negativo.")
    if round(anterior, 2) != round(novo, 2) and not str(justificativa or "").strip():
        raise ErroLogisticaOS("Informe uma justificativa para ajustar o frete.")
    return novo


def equipamento_tem_logistica_ativa(
    os_id: Any, equipamento_id: str | None, role: str
) -> bool:
    """Indica se o equipamento possui envio/operação ainda não resolvida."""
    validar_acesso_logistica_os(role)
    oid, dados = _validar_os_definitiva(os_id)
    eid = str(equipamento_id or "").strip()
    for envio in dados.get("envios") or []:
        if str(envio.get("equipamento_id") or "").strip() == eid:
            return True
    for operacao in listar_operacoes_logisticas(
        source_type=SOURCE_TYPE_OS, source_id=oid
    ):
        if (
            str(operacao.get("equipamento_id") or "").strip() == eid
            and str(operacao.get("state") or "").upper() not in _ESTADOS_INATIVOS
        ):
            return True
        payload = _json(operacao.get("payload_json"), dict)
        if (
            str(payload.get("equipamento_id") or "").strip() == eid
            and str(operacao.get("state") or "").upper() not in _ESTADOS_INATIVOS
        ):
            return True
    return False


def _validar_os_definitiva(
    os_id: Any, *, permitir_arquivada: bool = False
) -> tuple[int, dict[str, Any]]:
    oid = _normalizar_os_id(os_id)
    dados = obter_os_para_logistica(oid)
    if not dados or not isinstance(dados.get("os"), dict):
        raise ErroLogisticaOS(
            "Esta entrada ainda não possui uma O.S. definitiva. "
            "Salve a entrada antes de cotar ou contratar frete."
        )
    status = _texto(dados["os"].get("status")).upper()
    if status == "EXCLUIDO" and not permitir_arquivada:
        raise ErroLogisticaOS("A O.S. está arquivada e não aceita nova contratação.")
    return oid, dados


def _equipamentos_persistidos(dados_os: dict[str, Any]) -> list[dict[str, Any]]:
    adicionais = _json((dados_os.get("os") or {}).get("dados_adicionais"), dict)
    persistidos = adicionais.get("equipamentos")
    normalizados = list(dados_os.get("equipamentos") or [])
    if isinstance(persistidos, list) and persistidos:
        resultado: list[dict[str, Any]] = []
        for indice, bruto in enumerate(persistidos):
            if not isinstance(bruto, dict):
                continue
            item_normalizado = normalizados[indice] if indice < len(normalizados) else {}
            resultado.append(
                {
                    **bruto,
                    "equipamento_id": str(bruto.get("equipamento_id") or ""),
                    "ref": f"equip-{indice}",
                    "assinatura": str(item_normalizado.get("assinatura") or ""),
                }
            )
        return resultado

    legado = dict((dados_os.get("os") or {}))
    itens = _json(legado.get("itens_detalhes"), list)
    normalizado = normalizados[0] if normalizados else {}
    return [
        {
            "equipamento": legado.get("equipamento", ""),
            "defeito": legado.get("defeito", ""),
            "itens": itens,
            "opcional": float(adicionais.get("opcional") or 0),
            "frete": float(adicionais.get("frete") or 0),
            "desconto": float(adicionais.get("desconto") or 0),
            "prazo": adicionais.get("prazo") or "7 dias úteis",
            "obs": adicionais.get("obs") or "",
            "ref": "equip-0",
            "equipamento_id": "",
            "assinatura": str(normalizado.get("assinatura") or ""),
        }
    ]


def _resolver_equipamento(
    dados_os: dict[str, Any], equipamento_ref: str | None
) -> tuple[int, dict[str, Any]]:
    equipamentos = _equipamentos_persistidos(dados_os)
    if not equipamentos:
        raise ErroLogisticaOS("A O.S. não possui equipamento persistido.")
    ref = _texto(equipamento_ref)
    if not ref and len(equipamentos) == 1:
        ref = "equip-0"
    if not ref:
        raise ErroLogisticaOS(
            "Selecione explicitamente o equipamento que receberá o frete."
        )
    try:
        indice = int(ref.removeprefix("equip-"))
    except ValueError:
        raise ErroLogisticaOS("Equipamento selecionado inválido para esta O.S.")
    if indice < 0 or indice >= len(equipamentos):
        raise ErroLogisticaOS("O equipamento selecionado não pertence à O.S.")
    if not str(equipamentos[indice].get("equipamento_id") or "").strip():
        raise ErroLogisticaOS(
            "O equipamento não possui identidade imutável. "
            "A estrutura da O.S. precisa ser migrada antes da contratação."
        )
    return indice, equipamentos[indice]


def obter_estado_logistica_os(
    os_id: Any, role: str, *, somente_visual: bool = False
) -> dict[str, Any]:
    """Retorna O.S. definitiva, envios e operações sem contratar nada."""
    if somente_visual:
        from core.logistica.acesso import pode_abrir_interface_logistica

        if not pode_abrir_interface_logistica(role):
            validar_acesso_logistica_os(role)
    else:
        validar_acesso_logistica_os(role)
    garantir_estrutura_logistica()
    oid, dados = _validar_os_definitiva(os_id, permitir_arquivada=True)
    operacoes = listar_operacoes_logisticas(source_type=SOURCE_TYPE_OS, source_id=oid)
    return {
        "os_id": oid,
        "os": dados["os"],
        "cliente_endereco": dados.get("cliente_endereco", ""),
        "equipamentos": _equipamentos_persistidos(dados),
        "envios": list(dados.get("envios") or []),
        "operacoes": operacoes,
        "arquivada": str((dados["os"] or {}).get("status") or "").upper()
        == "EXCLUIDO",
        "logistica_revision": str(
            _json((dados["os"] or {}).get("dados_adicionais"), dict).get(
                "logistica_revision"
            )
            or ""
        ),
    }


def cotar_fretes_os(
    os_id: Any,
    role: str,
    equipamento_ref: str | None,
    dados_cotacao: dict[str, Any],
) -> list[dict[str, Any]]:
    """Valida acesso/O.S. e executa a cotação pelos provedores existentes."""
    validar_acesso_logistica_os(role)
    garantir_estrutura_logistica()
    _, dados = _validar_os_definitiva(os_id)
    _resolver_equipamento(dados, equipamento_ref)
    return cotar_fretes(dados_cotacao)


def _operacao_ativa(
    conn: Any, os_id: int
) -> dict[str, Any] | None:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT * FROM operacoes_logisticas
        WHERE source_type = 'OS' AND source_id = ?
        ORDER BY id DESC
        """,
        (os_id,),
    )
    for row in cur.fetchall():
        colunas = [desc[0] for desc in cur.description]
        operacao = dict(zip(colunas, row))
        if str(operacao.get("state") or "").upper() not in _ESTADOS_INATIVOS:
            return operacao
    return None


def _envio_ativo(conn: Any, os_id: int) -> dict[str, Any] | None:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT * FROM envios
        WHERE os_id = ? AND UPPER(COALESCE(status_envio, '')) <> 'CANCELADO'
        ORDER BY id DESC
        LIMIT 1
        """,
        (os_id,),
    )
    row = cur.fetchone()
    if not row:
        return None
    return dict(zip([desc[0] for desc in cur.description], row))


def _payload_contratacao(
    os_id: int,
    equipamento_ref: str,
    equipamento: dict[str, Any],
    cotacao: dict[str, Any],
    volumes: list[dict[str, Any]],
    valor_cobrado: float,
    destinatario: dict[str, Any] | None = None,
    remetente: dict[str, Any] | None = None,
    os_revision: str = "",
) -> dict[str, Any]:
    return {
        "os_id": os_id,
        "equipamento_ref": equipamento_ref,
        "equipamento_id": str(equipamento.get("equipamento_id") or ""),
        "equipamento_assinatura": equipamento.get("assinatura"),
        "os_revision": str(os_revision or ""),
        "cotacao": cotacao,
        "volumes": volumes,
        "valor_cobrado_cliente": float(valor_cobrado),
        "destinatario": dict(destinatario or {}),
        "remetente": dict(remetente or {}),
    }


def _criar_operacao_reservada(
    os_id: int,
    equipamento_ref: str,
    equipamento: dict[str, Any],
    cotacao: dict[str, Any],
    volumes: list[dict[str, Any]],
    valor_cobrado: float,
    destinatario: dict[str, Any] | None = None,
    remetente: dict[str, Any] | None = None,
    os_revision: str = "",
) -> tuple[str, dict[str, Any]]:
    operation_id = f"os-{os_id}-{uuid.uuid4().hex}"
    payload = _payload_contratacao(
        os_id,
        equipamento_ref,
        equipamento,
        cotacao,
        volumes,
        valor_cobrado,
        destinatario,
        remetente,
        os_revision,
    )
    with config.get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        if _envio_ativo(conn, os_id):
            conn.rollback()
            raise ErroLogisticaOS(
                "Esta O.S. já possui envio. Consulte o rastreamento em vez de contratar outro."
            )
        ativa = _operacao_ativa(conn, os_id)
        if ativa:
            conn.rollback()
            estado = str(ativa.get("state") or "").upper()
            if estado == OPERACAO_PENDENTE_CONCILIACAO:
                raise OperacaoPendenteConciliacao(
                    "Existe contratação externa pendente de conciliação. "
                    "Não será gerada uma nova etiqueta.",
                    str(ativa.get("operation_id") or ""),
                )
            raise ErroLogisticaOS(
                f"Já existe uma operação logística da O.S. em andamento ({estado})."
            )
        cursor.execute(
            "SELECT id, status, dados_adicionais FROM orcamentos_aguardo WHERE id = ?",
            (os_id,),
        )
        row = cursor.fetchone()
        if not row or str(row[1] or "").upper() == "EXCLUIDO":
            conn.rollback()
            raise ErroLogisticaOS(
                "A O.S. definitiva não existe mais ou está arquivada."
            )
        criar_operacao_logistica(
            {
                "operation_id": operation_id,
                "source_type": SOURCE_TYPE_OS,
                "source_id": os_id,
                "provider": str(cotacao.get("provider") or "").lower(),
                "equipamento_id": str(equipamento.get("equipamento_id") or ""),
                "payload_json": payload,
            },
            conn=conn,
        )
        avancar_operacao_logistica(operation_id, OPERACAO_COTADO, conn=conn)
        avancar_operacao_logistica(operation_id, OPERACAO_CARTA_INICIADA, conn=conn)
        conn.commit()
    return operation_id, payload


def _marcar_pendente(
    operation_id: str,
    erro: BaseException,
    resultado_externo: dict[str, Any] | None = None,
) -> None:
    try:
        with config.get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            operacao = obter_operacao_logistica(operation_id, conn=conn)
            if not operacao:
                raise ErroLogisticaOS("Operação logística não encontrada.")
            estado = str(operacao.get("state") or "").upper()
            payload = _json(operacao.get("payload_json"), dict)
            payload["ultima_falha"] = str(erro)
            if resultado_externo:
                payload["resultado_externo"] = resultado_externo
            if estado == OPERACAO_CARTA_INICIADA:
                avancar_operacao_logistica(
                    operation_id, OPERACAO_CARTA_DESCONHECIDA, conn=conn
                )
                estado = OPERACAO_CARTA_DESCONHECIDA
            if estado == OPERACAO_CARTA_DESCONHECIDA:
                avancar_operacao_logistica(
                    operation_id,
                    OPERACAO_PENDENTE_CONCILIACAO,
                    conn=conn,
                    payload_json=payload,
                )
            conn.commit()
    except Exception as exc:
        logger.exception(
            "Falha ao registrar estado de conciliação da operação %s.",
            operation_id,
        )
        raise FalhaPersistirPendencia(operation_id, exc) from exc


def _marcar_falha_local(operation_id: str, erro: BaseException) -> None:
    with config.get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        operacao = obter_operacao_logistica(operation_id, conn=conn)
        if not operacao:
            conn.rollback()
            raise ErroLogisticaOS("Operação logística não encontrada.")
        estado = str(operacao.get("state") or "").upper()
        payload = _json(operacao.get("payload_json"), dict)
        payload["falha_local"] = str(erro)
        if estado != OPERACAO_CARTA_INICIADA:
            conn.rollback()
            raise ErroLogisticaOS(
                f"Não foi possível classificar a falha no estado {estado}."
            )
        avancar_operacao_logistica(
            operation_id,
            OPERACAO_FALHA,
            conn=conn,
            payload_json=payload,
        )
        conn.commit()


def _avancar_para_pendente(
    conn: Any,
    operation_id: str,
    estado: str,
    payload: dict[str, Any],
) -> str:
    """Conduz estados externos incertos até PENDENTE_CONCILIACAO."""
    if estado == OPERACAO_CARTA_INICIADA:
        avancar_operacao_logistica(
            operation_id, OPERACAO_CARTA_DESCONHECIDA, conn=conn
        )
        estado = OPERACAO_CARTA_DESCONHECIDA
    elif estado == OPERACAO_CARTA_CRIADA:
        avancar_operacao_logistica(
            operation_id, OPERACAO_CHECKOUT_INICIADO, conn=conn
        )
        estado = OPERACAO_CHECKOUT_INICIADO
    if estado == OPERACAO_CHECKOUT_INICIADO:
        avancar_operacao_logistica(
            operation_id, "CHECKOUT_DESCONHECIDO", conn=conn
        )
        estado = "CHECKOUT_DESCONHECIDO"
    if estado == OPERACAO_PENDENTE_CONCILIACAO:
        return estado
    avancar_operacao_logistica(
        operation_id,
        OPERACAO_PENDENTE_CONCILIACAO,
        conn=conn,
        payload_json=payload,
    )
    return OPERACAO_PENDENTE_CONCILIACAO


def _valor_equipamento(equipamento: dict[str, Any]) -> float:
    itens: list[float] = []
    for item in equipamento.get("itens") or []:
        if not isinstance(item, (list, tuple)) or len(item) < 4:
            continue
        status = str(item[4] if len(item) > 4 else "ATIVO").upper()
        if status == "REPROVADO":
            continue
        try:
            itens.append(float(item[3] or 0))
        except (TypeError, ValueError):
            itens.append(0.0)
    return float(
        OSCalculator.calcular_total(
            itens=itens,
            desconto=equipamento.get("desconto", 0),
            frete=equipamento.get("frete", 0),
            adicional=equipamento.get("opcional", 0),
        )
    )


def _total_equipamentos(equipamentos: list[dict[str, Any]]) -> float:
    return round(sum(_valor_equipamento(eq) for eq in equipamentos), 2)


def _assinatura_equipamento(equipamento: dict[str, Any]) -> str:
    relevante = {
        "descricao": _texto(equipamento.get("equipamento")),
        "defeito": _texto(equipamento.get("defeito")),
        "itens": list(equipamento.get("itens") or []),
    }
    serial = json.dumps(
        relevante, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(serial.encode("utf-8")).hexdigest()


def _persistir_na_os(
    conn: Any,
    os_id: int,
    equipamento_ref: str,
    assinatura: str,
    valor_cobrado: float,
    envio_id: int,
    operation_id: str,
    cotacao: dict[str, Any],
    revision_esperada: str,
    resultado_externo: dict[str, Any],
    equipamento_id_esperado: str,
) -> float:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT dados_adicionais, itens_detalhes, equipamento, defeito,
               sinal, valor_total, status
        FROM orcamentos_aguardo
        WHERE id = ?
        """,
        (os_id,),
    )
    row = cur.fetchone()
    if not row:
        raise ErroLogisticaOS("A O.S. deixou de existir.")
    if str(row[6] or "").strip().upper() == "EXCLUIDO":
        raise ErroLogisticaOS("A O.S. foi arquivada durante a contratação.")
    adicionais = _json(row[0], dict)
    revisao_atual = str(adicionais.get("logistica_revision") or "")
    if revisao_atual != str(revision_esperada or ""):
        raise ErroLogisticaOS(
            "A O.S. foi alterada durante a contratação. "
            "O resultado externo foi preservado para conciliação."
        )
    equipamentos = adicionais.get("equipamentos")
    if not isinstance(equipamentos, list) or not equipamentos:
        adicionais["equipamentos"] = [
            {
                "equipamento": row[2] or "",
                "defeito": row[3] or "",
                "itens": _json(row[1], list),
                "opcional": float(adicionais.get("opcional") or 0),
                "frete": float(adicionais.get("frete") or 0),
                "desconto": float(adicionais.get("desconto") or 0),
                "prazo": adicionais.get("prazo") or "7 dias úteis",
                "obs": adicionais.get("obs") or "",
            }
        ]
        equipamentos = adicionais["equipamentos"]
    indice = -1
    for posicao, item in enumerate(equipamentos):
        if (
            isinstance(item, dict)
            and str(item.get("equipamento_id") or "").strip()
            == str(equipamento_id_esperado or "").strip()
        ):
            indice = posicao
            break
    if indice < 0 and not equipamento_id_esperado:
        try:
            indice = int(equipamento_ref.removeprefix("equip-"))
        except ValueError:
            raise ErroLogisticaOS("Referência do equipamento inválida.")
    if indice < 0 or indice >= len(equipamentos):
        raise ErroLogisticaOS("O equipamento contratado não existe mais na O.S.")
    equipamento = dict(equipamentos[indice])
    equipamento_id = str(equipamento.get("equipamento_id") or "").strip()
    if not equipamento_id:
        raise ErroLogisticaOS(
            "O equipamento persistido não possui identidade imutável."
        )
    if assinatura and _assinatura_equipamento(equipamento) != assinatura:
        raise ErroLogisticaOS(
            "A O.S. foi alterada durante a contratação. A operação exige conciliação."
        )
    equipamento["frete"] = float(valor_cobrado)
    estado_custo = str(
        resultado_externo.get("custo_confirmado_estado")
        or (
            "CONFIRMADO"
            if resultado_externo.get("custo_real_transportadora") is not None
            else "NAO_INFORMADO"
        )
    ).upper()
    equipamento["logistica_custo_estimado"] = float(
        resultado_externo.get("custo_estimado")
        or resultado_externo.get("valor_cotado")
        or 0
    )
    equipamento["logistica_custo_contratado"] = (
        float(resultado_externo.get("custo_real_transportadora") or 0)
        if estado_custo == "CONFIRMADO"
        else 0.0
    )
    equipamento["logistica_custo_estado"] = estado_custo
    equipamento["logistica_valor_repassado"] = float(valor_cobrado)
    equipamento["logistica_envio_id"] = int(envio_id)
    equipamento["logistica_operation_id"] = operation_id
    equipamento["logistica_equipamento_id"] = equipamento_id
    equipamento["logistica_cotacao"] = dict(cotacao)
    equipamento["logistica_atualizado_em"] = _agora()
    equipamentos[indice] = equipamento
    adicionais["equipamentos"] = equipamentos
    if indice == 0:
        adicionais["frete"] = float(valor_cobrado)
    nova_revisao = uuid.uuid4().hex
    adicionais["logistica_revision"] = nova_revisao

    total = _total_equipamentos(equipamentos)
    total_recebido = 0.0
    try:
        from core.financeiro.repository import obter_total_recebido_os

        total_recebido = obter_total_recebido_os(cur, os_id) / 100.0
    except Exception:
        total_recebido = float(row[4] or 0.0)
    saldo = max(total - total_recebido, 0.0)
    cur.execute(
        """
        UPDATE orcamentos_aguardo
        SET dados_adicionais = ?, valor_total = ?, sinal = ?, saldo = ?
        WHERE id = ?
        """,
        (
            json.dumps(adicionais, ensure_ascii=False),
            total,
            total_recebido,
            saldo,
            os_id,
        ),
    )
    if cur.rowcount != 1:
        raise ErroLogisticaOS("Falha ao atualizar o frete na O.S.")
    return total, nova_revisao


def _dados_envio_resultado(
    payload: dict[str, Any],
    resultado: dict[str, Any],
    os_id: int,
    operation_id: str,
) -> dict[str, Any]:
    cotacao = dict(payload.get("cotacao") or {})
    volumes = normalizar_volumes(payload.get("volumes"))
    agora = _agora()
    valor_cobrado = float(payload.get("valor_cobrado_cliente") or 0)
    custo_estimado = float(
        resultado.get("custo_estimado") or cotacao.get("valor_cotado") or 0
    )
    custo_confirmado = resultado.get("custo_real_transportadora")
    estado_custo = str(
        resultado.get("custo_confirmado_estado")
        or ("CONFIRMADO" if custo_confirmado is not None else "NAO_INFORMADO")
    ).upper()
    custo_confirmado_float = (
        float(custo_confirmado)
        if custo_confirmado is not None and estado_custo == "CONFIRMADO"
        else 0.0
    )
    return {
        "os_id": os_id,
        "source_type": SOURCE_TYPE_OS,
        "source_id": os_id,
        "provider": str(resultado.get("provider") or cotacao.get("provider") or ""),
        "provider_shipment_id": str(
            resultado.get("provider_shipment_id") or ""
        ),
        "transportadora": str(
            resultado.get("transportadora") or cotacao.get("transportadora") or ""
        ),
        "servico": str(resultado.get("servico") or cotacao.get("servico") or ""),
        "codigo_rastreio": str(resultado.get("codigo_rastreio") or ""),
        "tracking_url": str(resultado.get("tracking_url") or ""),
        "label_url": str(
            resultado.get("label_url") or resultado.get("tracking_url") or ""
        ),
        "valor_frete": valor_cobrado,
        "valor_cotado": float(
            resultado.get("valor_cotado") or cotacao.get("valor_cotado") or 0
        ),
        "valor_cobrado_cliente": valor_cobrado,
        "valor_repassado_cliente": valor_cobrado,
        "custo_real_transportadora": float(
            custo_confirmado_float
        ),
        "custo_estimado": custo_estimado,
        "custo_confirmado_estado": estado_custo,
        "custo_confirmado_origem": str(
            resultado.get("custo_confirmado_origem")
            or ("COTACAO" if estado_custo != "CONFIRMADO" else "CONTRATACAO")
        ),
        "resultado_frete": float(
            (
                resultado.get("resultado_frete")
                if resultado.get("resultado_frete") is not None
                else valor_cobrado - custo_confirmado_float
            )
            if estado_custo == "CONFIRMADO"
            else 0.0
        ),
        "peso": sum(float(volume.get("peso_kg") or 0) for volume in volumes),
        "dims_json": serializar_volumes(volumes),
        "status_envio": str(resultado.get("status_envio") or "CONTRATADO").upper(),
        "data_envio": agora,
        "previsao_entrega": str(cotacao.get("prazo_dias") or ""),
        "quote_id": str(cotacao.get("provider_quote_id") or ""),
        "modalidade_entrega": "TRANSPORTADORA",
        "destinatario_json": json.dumps(
            payload.get("destinatario") or {}, ensure_ascii=False
        ),
        "contratado_em": agora,
        "payload_json": json.dumps(
            {
                "operation_id": operation_id,
                "resultado": resultado,
                "cotacao": cotacao,
                "equipamento_ref": payload.get("equipamento_ref"),
            },
            ensure_ascii=False,
        ),
        "equipamento_id": str(payload.get("equipamento_id") or ""),
        "operation_id": operation_id,
    }


def _persistir_resultado_externo(
    operation_id: str,
    payload: dict[str, Any],
    resultado: dict[str, Any],
    os_id: int,
) -> dict[str, Any]:
    provider_id = _texto(resultado.get("provider_shipment_id"))
    if not provider_id:
        raise ErroLogisticaOS(
            "O provedor não retornou identificador definitivo do envio."
        )
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        operacao = obter_operacao_logistica(operation_id, conn=conn)
        if not operacao:
            conn.rollback()
            raise ErroLogisticaOS("Operação logística não encontrada.")
        if str(operacao.get("source_type") or "").upper() != SOURCE_TYPE_OS:
            conn.rollback()
            raise ErroLogisticaOS("Operação não pertence a uma O.S.")
        if int(operacao.get("source_id") or 0) != int(os_id):
            conn.rollback()
            raise ErroLogisticaOS("Operação vinculada a outra O.S.")
        estado = str(operacao.get("state") or "").upper()
        if _texto(resultado.get("provider") or "").lower() != _texto(
            operacao.get("provider") or ""
        ).lower():
            conn.rollback()
            raise ErroLogisticaOS(
                "O identificador externo retornado não pertence ao provedor da operação."
            )
        verificar_envio_externo_livre(
            str(operacao.get("provider") or ""),
            provider_id,
            os_id,
            conn=conn,
        )
        verificar_operacao_externa_livre(
            str(operacao.get("provider") or ""),
            provider_id,
            os_id,
            operation_id,
            conn=conn,
        )
        if estado == OPERACAO_PENDENTE_CONCILIACAO:
            avancar_operacao_logistica(
                operation_id,
                OPERACAO_ETIQUETA_GERADA,
                conn=conn,
                provider_operation_id=provider_id,
                payload_json={
                    **payload,
                    "resultado_externo": resultado,
                },
                contratado_em=_agora(),
            )
        elif estado == OPERACAO_CARTA_INICIADA:
            avancar_operacao_logistica(operation_id, OPERACAO_CARTA_CRIADA, conn=conn)
            avancar_operacao_logistica(
                operation_id, OPERACAO_CHECKOUT_INICIADO, conn=conn
            )
            avancar_operacao_logistica(operation_id, OPERACAO_PAGO, conn=conn)
            avancar_operacao_logistica(
                operation_id,
                OPERACAO_ETIQUETA_GERADA,
                conn=conn,
                provider_operation_id=provider_id,
                payload_json={
                    **payload,
                    "resultado_externo": resultado,
                },
                contratado_em=_agora(),
            )
        else:
            conn.rollback()
            raise ErroLogisticaOS(
                f"Estado da operação não permite finalizar contratação ({estado})."
            )

        envio = _dados_envio_resultado(payload, resultado, os_id, operation_id)
        envio_id = int(criar_envio(envio, conn=conn))
        _, nova_revisao = _persistir_na_os(
            conn,
            os_id,
            str(payload["equipamento_ref"]),
            str(payload.get("equipamento_assinatura") or ""),
            float(payload.get("valor_cobrado_cliente") or 0),
            envio_id,
            operation_id,
            dict(payload.get("cotacao") or {}),
            str(payload.get("os_revision") or ""),
            resultado,
            str(payload.get("equipamento_id") or ""),
        )
        vincular_operacao_a_os(operation_id, os_id, conn=conn)
        conn.commit()
        return {
            **envio,
            "id": envio_id,
            "operation_id": operation_id,
            "os_id": os_id,
            "logistica_revision": nova_revisao,
        }


def contratar_frete_os(
    os_id: Any,
    role: str,
    equipamento_ref: str | None,
    cotacao: dict[str, Any],
    dados_envio: dict[str, Any],
    valor_cobrado: Any,
    *,
    contratador: Callable[[dict[str, Any]], dict[str, Any]] = criar_etiqueta,
) -> dict[str, Any]:
    """Contrata somente após confirmação da UI e persiste tudo localmente."""
    validar_acesso_logistica_os(role)
    garantir_estrutura_logistica()
    oid, dados_os = _validar_os_definitiva(os_id)
    _, equipamento = _resolver_equipamento(dados_os, equipamento_ref)
    volumes = normalizar_volumes(dados_envio.get("volumes"))
    try:
        valor = float(valor_cobrado)
    except (TypeError, ValueError):
        raise ErroLogisticaOS("Valor cobrado do cliente inválido.")
    if valor < 0:
        raise ErroLogisticaOS("Valor cobrado do cliente não pode ser negativo.")
    cotacao_final = dict(cotacao or {})
    if not cotacao_final.get("provider"):
        raise ErroLogisticaOS("Selecione uma cotação válida.")
    provider = str(cotacao_final.get("provider") or "").strip().lower()
    if (
        contratador is criar_etiqueta
        and provider in {"superfrete", "melhor_envio"}
        and not credencial_disponivel(provider)
    ):
        raise ErroLogisticaOS(
            f"Credencial do provedor {provider} não configurada."
        )
    if float(cotacao_final.get("service_id") or 0) <= 0:
        raise ErroLogisticaOS("A cotação selecionada não possui serviço válido.")
    equipamento_ref_final = str(
        equipamento_ref or _texto(equipamento.get("ref")) or "equip-0"
    )
    os_revision = str(
        _json((dados_os.get("os") or {}).get("dados_adicionais"), dict).get(
            "logistica_revision"
        )
        or ""
    )
    operation_id, payload = _criar_operacao_reservada(
        oid,
        equipamento_ref_final,
        equipamento,
        cotacao_final,
        volumes,
        valor,
        dict(dados_envio.get("destinatario") or {}),
        dict(dados_envio.get("remetente") or {}),
        os_revision,
    )
    envio = {
        **dict(dados_envio),
        "oficina_id": str(dados_envio.get("oficina_id") or resolver_oficina_id()),
        "provider": cotacao_final.get("provider"),
        "cotacao": cotacao_final,
        "volumes": volumes,
        "valor_cobrado_cliente": valor,
        "valor_segurado": float(dados_envio.get("valor_segurado") or 0),
        "modalidade_entrega": "TRANSPORTADORA",
        "os_id": oid,
        "referencia": f"OS-{oid}",
    }
    try:
        resultado = contratador(envio)
    except LicencaLogisticaInativa as exc:
        _marcar_falha_local(operation_id, exc)
        raise
    except Exception as exc:
        _marcar_pendente(operation_id, exc)
        raise OperacaoPendenteConciliacao(
            "A resposta do provedor ficou incerta. Não contrate novamente; "
            "reconcilie esta operação.",
            operation_id,
        ) from exc
    try:
        return _persistir_resultado_externo(
            operation_id, payload, dict(resultado or {}), oid
        )
    except LicencaLogisticaInativa:
        raise
    except Exception as exc:
        _marcar_pendente(operation_id, exc, dict(resultado or {}))
        raise OperacaoPendenteConciliacao(
            "A contratação foi respondida pelo provedor, mas o vínculo local "
            "não foi concluído. Use a conciliação; não crie outra etiqueta.",
            operation_id,
        ) from exc


def consultar_rastreamento_os(
    os_id: Any, role: str, envio_id: int
) -> dict[str, Any]:
    """Consulta o provedor existente e persiste status/eventos idempotentes."""
    validar_acesso_logistica_os(role)
    garantir_estrutura_logistica()
    oid, dados_os = _validar_os_definitiva(
        os_id, permitir_arquivada=True
    )
    envio = next(
        (
            item
            for item in (dados_os.get("envios") or [])
            if int(item.get("id") or 0) == int(envio_id)
        ),
        None,
    )
    if not envio:
        raise ErroLogisticaOS("Envio não pertence à O.S. informada.")
    resultado = rastrear_envio(envio)
    extras: dict[str, Any] = {}
    if resultado.get("codigo_rastreio") not in (None, ""):
        extras["codigo_rastreio"] = resultado.get("codigo_rastreio")
    atualizar_status_envio(
        int(envio_id),
        str(resultado.get("status") or envio.get("status_envio") or "CONTRATADO"),
        **extras,
    )
    for evento in resultado.get("eventos") or []:
        if not isinstance(evento, dict) or not _texto(evento.get("event_id")):
            continue
        registrar_evento(
            str(envio.get("provider") or ""),
            _texto(evento.get("event_id")),
            str(evento.get("status") or ""),
            json.dumps(evento.get("payload") or {}, ensure_ascii=False),
        )
    return resultado


def conciliar_contratacao_os(
    os_id: Any,
    role: str,
    operation_id: str,
    provider_shipment_id: str,
    *,
    confirmado_por: str = "",
    justificativa: str = "",
) -> dict[str, Any]:
    """Concilia uma operação externa conhecida sem gerar nova cobrança/etiqueta."""
    validar_acesso_logistica_os(role)
    garantir_estrutura_logistica()
    oid, _ = _validar_os_definitiva(os_id, permitir_arquivada=True)
    operacao = obter_operacao_logistica(operation_id)
    if not operacao:
        raise ErroLogisticaOS("Operação de conciliação não encontrada.")
    if (
        str(operacao.get("source_type") or "").upper() != SOURCE_TYPE_OS
        or int(operacao.get("source_id") or 0) != oid
    ):
        raise ErroLogisticaOS("A operação não pertence à O.S. informada.")
    estado = str(operacao.get("state") or "").upper()
    if estado not in _ESTADOS_RECUPERAVEIS:
        raise ErroLogisticaOS("A operação não está pendente de conciliação.")
    provider_id = _texto(provider_shipment_id)
    if not provider_id:
        raise ErroLogisticaOS("Informe o identificador externo da contratação.")
    usuario_confirmacao = _texto(confirmado_por)
    motivo_confirmacao = _texto(justificativa)
    if not usuario_confirmacao or not motivo_confirmacao:
        raise ErroLogisticaOS(
            "A conciliação exige usuário e justificativa da confirmação manual."
        )
    provider_id_registrado = _texto(operacao.get("provider_operation_id"))
    if provider_id_registrado and provider_id_registrado != provider_id:
        raise ErroLogisticaOS(
            "O identificador informado não corresponde à operação externa registrada."
        )
    payload = _json(operacao.get("payload_json"), dict)
    historico_conciliacao = list(payload.get("historico_conciliacao") or [])
    historico_conciliacao.append(
        {
            "provider_shipment_id": provider_id,
            "usuario": usuario_confirmacao,
            "justificativa": motivo_confirmacao,
            "data_hora": _agora(),
        }
    )
    payload["historico_conciliacao"] = historico_conciliacao
    cotacao = dict(payload.get("cotacao") or {})
    _, dados_atualizados = _validar_os_definitiva(
        oid, permitir_arquivada=True
    )
    equipamento_atual = next(
        (
            item
            for item in _equipamentos_persistidos(dados_atualizados)
            if str(item.get("equipamento_id") or "").strip()
            == str(payload.get("equipamento_id") or "").strip()
        ),
        None,
    )
    if equipamento_atual is None:
        raise ErroLogisticaOS(
            "O equipamento da contratação não existe mais na O.S."
        )
    if (
        payload.get("equipamento_assinatura")
        and _assinatura_equipamento(equipamento_atual)
        != str(payload.get("equipamento_assinatura") or "")
    ):
        raise ErroLogisticaOS(
            "O equipamento foi alterado desde a contratação; revise manualmente "
            "antes de conciliar."
        )
    payload["os_revision"] = str(
        _json(
            (dados_atualizados.get("os") or {}).get("dados_adicionais"), dict
        ).get("logistica_revision")
        or ""
    )
    envio_consulta = {
        "provider": operacao.get("provider"),
        "provider_shipment_id": provider_id,
        "status_envio": "",
        "codigo_rastreio": "",
    }
    rastreio = rastrear_envio(envio_consulta)
    resultado_externo = dict(payload.get("resultado_externo") or {})
    resultado = {
        **resultado_externo,
        **rastreio,
        "provider": operacao.get("provider"),
        "provider_shipment_id": provider_id,
        "codigo_rastreio": rastreio.get("codigo_rastreio") or "",
        "status_envio": rastreio.get("status") or "CONTRATADO",
        "transportadora": cotacao.get("transportadora") or "",
        "servico": cotacao.get("servico") or "",
        "valor_cotado": (
            resultado_externo.get("valor_cotado")
            or cotacao.get("valor_cotado")
            or 0
        ),
        "valor_cobrado_cliente": payload.get("valor_cobrado_cliente") or 0,
        "custo_estimado": (
            resultado_externo.get("custo_estimado")
            or cotacao.get("valor_cotado")
            or 0
        ),
        "custo_real_transportadora": float(
            resultado_externo.get("custo_real_transportadora") or 0
        ),
        "custo_confirmado_estado": str(
            resultado_externo.get("custo_confirmado_estado")
            or "NAO_INFORMADO"
        ),
        "custo_confirmado_origem": str(
            resultado_externo.get("custo_confirmado_origem") or "COTACAO"
        ),
    }
    if (
        str(resultado["custo_confirmado_estado"]).upper() == "CONFIRMADO"
        and resultado.get("resultado_frete") is None
    ):
        resultado["resultado_frete"] = (
            float(resultado.get("valor_cobrado_cliente") or 0)
            - float(resultado.get("custo_real_transportadora") or 0)
        )
    if estado != OPERACAO_PENDENTE_CONCILIACAO:
        with config.get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            operacao_atual = obter_operacao_logistica(operation_id, conn=conn)
            estado_atual = str((operacao_atual or {}).get("state") or "").upper()
            if estado_atual != OPERACAO_PENDENTE_CONCILIACAO:
                _avancar_para_pendente(
                    conn,
                    operation_id,
                    estado_atual,
                    {
                        **payload,
                        "revisao_manual": {
                            "provider_shipment_id": provider_id,
                            "data_hora": _agora(),
                        },
                    },
                )
            conn.commit()
    arquivada = str(
        (dados_atualizados.get("os") or {}).get("status") or ""
    ).upper() == "EXCLUIDO"
    if arquivada:
        with config.get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            operacao_atual = obter_operacao_logistica(operation_id, conn=conn)
            if not operacao_atual:
                conn.rollback()
                raise ErroLogisticaOS("Operação logística não encontrada.")
            estado_atual = str(operacao_atual.get("state") or "").upper()
            if estado_atual not in _ESTADOS_RECUPERAVEIS:
                conn.rollback()
                raise ErroLogisticaOS("A operação deixou de estar recuperável.")
            verificar_envio_externo_livre(
                str(operacao.get("provider") or ""), provider_id, oid, conn=conn
            )
            verificar_operacao_externa_livre(
                str(operacao.get("provider") or ""),
                provider_id,
                oid,
                operation_id,
                conn=conn,
            )
            cur.execute(
                "SELECT * FROM envios WHERE os_id = ? AND operation_id = ?",
                (oid, operation_id),
            )
            row_envio = cur.fetchone()
            if row_envio:
                colunas_envio = [desc[0] for desc in cur.description]
                envio_existente = dict(zip(colunas_envio, row_envio))
            else:
                envio_dados = _dados_envio_resultado(
                    payload, resultado, oid, operation_id
                )
                envio_id = int(criar_envio(envio_dados, conn=conn))
                envio_existente = {**envio_dados, "id": envio_id}
            payload["conciliacao_arquivada"] = {
                "data_hora": _agora(),
                "observacao": (
                    "Envio externo identificado. O.S. arquivada: nenhum "
                    "valor financeiro foi relançado."
                ),
            }
            atualizar_operacao_logistica(
                operation_id,
                {
                    "provider_operation_id": provider_id,
                    "payload_json": {**payload, "resultado_externo": resultado},
                    "contratado_em": _agora(),
                },
                conn=conn,
            )
            if estado_atual == OPERACAO_PENDENTE_CONCILIACAO:
                avancar_operacao_logistica(
                    operation_id,
                    OPERACAO_ETIQUETA_GERADA,
                    conn=conn,
                )
                vincular_operacao_a_os(operation_id, oid, conn=conn)
            conn.commit()
            return {
                **envio_existente,
                "operation_id": operation_id,
                "os_id": oid,
                "financeiro_atualizado": False,
                "logistica_revision": str(
                    _json(
                        (dados_atualizados.get("os") or {}).get(
                            "dados_adicionais"
                        ),
                        dict,
                    ).get("logistica_revision")
                    or ""
                ),
            }
    return _persistir_resultado_externo(operation_id, payload, resultado, oid)


def cancelar_reserva_pendente_os(
    os_id: Any,
    role: str,
    operation_id: str,
    *,
    confirmado_sem_contratacao_externa: bool,
) -> None:
    """Cancela localmente reserva incerta após confirmação expressa do operador."""
    validar_acesso_logistica_os(role)
    garantir_estrutura_logistica()
    oid, _ = _validar_os_definitiva(os_id, permitir_arquivada=True)
    if not confirmado_sem_contratacao_externa:
        raise ErroLogisticaOS(
            "O cancelamento exige confirmação de que não houve cobrança ou etiqueta externa."
        )
    with config.get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        operacao = obter_operacao_logistica(operation_id, conn=conn)
        if (
            not operacao
            or str(operacao.get("source_type") or "").upper() != SOURCE_TYPE_OS
            or int(operacao.get("source_id") or 0) != oid
        ):
            conn.rollback()
            raise ErroLogisticaOS("A operação não pertence à O.S. informada.")
        estado = str(operacao.get("state") or "").upper()
        if estado not in _ESTADOS_RECUPERAVEIS:
            conn.rollback()
            raise ErroLogisticaOS("A operação não está em estado recuperável.")
        payload = _json(operacao.get("payload_json"), dict)
        payload["cancelamento_local_confirmado_em"] = _agora()
        payload["cancelamento_local_motivo"] = (
            "Operador confirmou que não houve cobrança ou etiqueta externa."
        )
        if estado != OPERACAO_PENDENTE_CONCILIACAO:
            _avancar_para_pendente(conn, operation_id, estado, payload)
        avancar_operacao_logistica(
            operation_id, OPERACAO_CANCELADO, conn=conn, payload_json=payload
        )
        conn.commit()


_CANCELAMENTO_PROVEDORES = frozenset({"superfrete", "melhor_envio"})


def _payload_cancelamento(envio: dict[str, Any]) -> dict[str, Any]:
    return _json((envio or {}).get("payload_json"), dict)


def _registrar_evidencia_cancelamento(
    envio: dict[str, Any], evidencia: dict[str, Any], *, cancelado: bool = False
) -> None:
    """Preserva evidencia da tentativa em payload_json (historico completo)."""
    payload = _payload_cancelamento(envio)
    historico = list(payload.get("cancelamento_historico") or [])
    historico.append(dict(evidencia))
    payload["cancelamento_historico"] = historico
    payload["cancelamento"] = dict(evidencia)
    payload_json = json.dumps(payload, ensure_ascii=False)
    envio_id = int(envio["id"])
    if cancelado:
        atualizar_status_envio(
            envio_id,
            "CANCELADO",
            cancelado_em=_agora(),
            payload_json=payload_json,
        )
    else:
        atualizar_envio(envio_id, {"payload_json": payload_json})
    try:
        registrar_evento(
            str(envio.get("provider") or ""),
            "cancelamento-"
            + str(evidencia.get("estado") or "").lower()
            + "-"
            + str(envio.get("provider_shipment_id") or ""),
            str(evidencia.get("estado") or ""),
            json.dumps(evidencia, ensure_ascii=False),
        )
    except Exception:
        logger.warning("Falha ao registrar evento de cancelamento do envio %s.", envio_id)


def _avancar_operacao_cancelada(envio: dict[str, Any]) -> None:
    operation_id = str((envio or {}).get("operation_id") or "").strip()
    if not operation_id:
        return
    try:
        operacao = obter_operacao_logistica(operation_id)
        if operacao and str(operacao.get("state") or "").upper() == "VINCULADO":
            avancar_operacao_logistica(operation_id, OPERACAO_CANCELADO)
    except Exception:
        logger.warning(
            "Cancelamento confirmado, mas nao foi possivel avancar a operacao %s; "
            "a evidencia permanece no envio.",
            operation_id,
        )


def _classificar_erro_cancelamento(exc: BaseException) -> str:
    """Classifica o erro do provedor sem presumir sucesso nem repetir POST."""
    payload = getattr(exc, "payload", None)
    codigo = payload.get("codigo") if isinstance(payload, dict) else None
    if codigo == "NAO_CONFIRMADO":
        return "RECUSADO"
    if isinstance(exc, ErroProvedorLocal):
        return "NAO_PERMITIDO" if codigo == "NAO_CANCELAVEL" else "RECUSADO"
    if isinstance(exc, ErroProvedor):
        status = exc.status
        if status == 409:
            return "CONSULTAR_409"
        if status == 403:
            return "NAO_PERMITIDO"
        if status in (401, 404, 400, 422):
            return "RECUSADO"
        return "PENDENTE_CONCILIACAO"
    return "PENDENTE_CONCILIACAO"


def _consultar_cancelado_externo(
    envio: dict[str, Any], oficina_id: str, consultor: Callable[[dict[str, Any]], dict[str, Any]] | None
) -> tuple[bool, str, dict[str, Any]]:
    consulta = {
        "provider": str(envio.get("provider") or ""),
        "provider_shipment_id": str(envio.get("provider_shipment_id") or ""),
        "oficina_id": str(oficina_id or ""),
        "status_envio": str(envio.get("status_envio") or ""),
        "codigo_rastreio": str(envio.get("codigo_rastreio") or ""),
    }
    bruto = (consultor or rastrear_envio)(consulta)
    bruto = dict(bruto or {}) if isinstance(bruto, dict) else {}
    status_ext = str(bruto.get("status") or "").strip().upper()
    return ("CANCEL" in status_ext), status_ext, bruto


def cancelar_envio_os(
    os_id: Any,
    role: str,
    envio_id: int,
    *,
    motivo: str = "",
    oficina_id: str = "",
    cancelador: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    consultor: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Cancela externamente a remessa contratada, sem falso sucesso local.

    Fluxo: ja cancelada localmente retorna sem chamada externa; pendencia
    anterior e conciliada consultando o provedor antes de qualquer novo
    POST; tentativa nova faz uma unica solicitacao (cancelamento nunca e
    repetido automaticamente). Timeout/429/5xx geram pendencia preservada
    no envio. Nao altera valores financeiros nem apaga etiqueta/historico;
    reembolso do provedor e apenas registrado como nao informado.
    """
    validar_acesso_logistica_os(role)
    garantir_estrutura_logistica()
    oid, dados = _validar_os_definitiva(os_id, permitir_arquivada=True)
    envio = next(
        (
            item
            for item in (dados.get("envios") or [])
            if isinstance(item, dict) and int(item.get("id") or 0) == int(envio_id)
        ),
        None,
    )
    if envio is None:
        raise ErroLogisticaOS("Envio não pertence à O.S. informada.")
    provider = str(envio.get("provider") or "").strip().lower()
    if provider not in _CANCELAMENTO_PROVEDORES:
        raise ErroLogisticaOS(
            f"Provedor {provider or '—'} não suporta cancelamento externo."
        )
    shipment_id = str(envio.get("provider_shipment_id") or "").strip()
    if not shipment_id:
        raise ErroLogisticaOS("Envio sem identificador externo para cancelar.")
    oficina_resolvida = str(oficina_id or "").strip() or resolver_oficina_id()

    def montar_resultado(
        estado: str,
        detalhe: str = "",
        externo: dict[str, Any] | None = None,
        cancelado_em: str = "",
    ) -> dict[str, Any]:
        return {
            "id": int(envio["id"]),
            "os_id": oid,
            "provider": provider,
            "provider_shipment_id": shipment_id,
            "status_envio": (
                "CANCELADO"
                if estado in ("CONFIRMADO", "JA_CANCELADO")
                else str(envio.get("status_envio") or "")
            ),
            "cancelamento_estado": estado,
            "cancelamento_confirmado": estado in ("CONFIRMADO", "JA_CANCELADO"),
            "cancelado_em": str(cancelado_em or envio.get("cancelado_em") or ""),
            "detalhe": detalhe,
            "reembolso_estado": "NAO_INFORMADO",
            "resultado_externo": dict(externo or {}),
        }

    def nova_evidencia(
        estado: str, detalhe: str = "", status_http: Any = None, origem: str = "PROVEDOR"
    ) -> dict[str, Any]:
        return {
            "estado": estado,
            "registrado_em": _agora(),
            "motivo": str(motivo or "").strip(),
            "detalhe": detalhe,
            "status_http": status_http,
            "origem": origem,
            "provider": provider,
            "provider_shipment_id": shipment_id,
        }

    if (
        str(envio.get("status_envio") or "").strip().upper() == "CANCELADO"
        or str(envio.get("cancelado_em") or "").strip()
    ):
        return montar_resultado(
            "JA_CANCELADO",
            detalhe="Remessa ja estava cancelada localmente; nenhuma chamada externa foi feita.",
        )

    evidencia_atual = _payload_cancelamento(envio).get("cancelamento") or {}
    if (
        isinstance(evidencia_atual, dict)
        and evidencia_atual.get("estado") == "PENDENTE_CONCILIACAO"
    ):
        try:
            cancelado_ext, status_ext, bruto = _consultar_cancelado_externo(
                envio, oficina_resolvida, consultor
            )
        except Exception as exc:
            evidencia = nova_evidencia(
                "PENDENTE_CONCILIACAO",
                detalhe=f"Consulta de conciliacao falhou: {exc}",
                origem="CONSULTA",
            )
            _registrar_evidencia_cancelamento(envio, evidencia)
            return montar_resultado(
                "PENDENTE_CONCILIACAO",
                detalhe="Cancelamento pendente de conciliacao; nao repita a solicitacao.",
            )
        if cancelado_ext:
            evidencia = nova_evidencia(
                "CONFIRMADO",
                detalhe=f"Cancelamento confirmado por consulta ({status_ext}).",
                origem="CONSULTA",
            )
            _registrar_evidencia_cancelamento(envio, evidencia, cancelado=True)
            _avancar_operacao_cancelada(envio)
            return montar_resultado(
                "CONFIRMADO",
                detalhe="Cancelamento confirmado pelo provedor.",
                externo=bruto,
                cancelado_em=_agora(),
            )
        if status_ext:
            evidencia = nova_evidencia(
                "NAO_CONFIRMADO",
                detalhe=f"Consulta ao provedor retornou status {status_ext}.",
                origem="CONSULTA",
            )
            _registrar_evidencia_cancelamento(envio, evidencia)
            return montar_resultado(
                "NAO_CONFIRMADO",
                detalhe="Provedor nao confirmou cancelamento; status externo preservado.",
                externo=bruto,
            )
        evidencia = nova_evidencia(
            "PENDENTE_CONCILIACAO",
            detalhe="Consulta ao provedor inconclusiva.",
            origem="CONSULTA",
        )
        _registrar_evidencia_cancelamento(envio, evidencia)
        return montar_resultado(
            "PENDENTE_CONCILIACAO",
            detalhe="Cancelamento pendente de conciliacao; nao repita a solicitacao.",
        )

    envio_externo = {
        "provider": provider,
        "provider_shipment_id": shipment_id,
        "oficina_id": oficina_resolvida,
        "motivo_cancelamento": str(motivo or "").strip(),
        "status_envio": str(envio.get("status_envio") or ""),
        "codigo_rastreio": str(envio.get("codigo_rastreio") or ""),
    }
    try:
        externo = (cancelador or cancelar_envio)(envio_externo)
    except Exception as exc:
        estado = _classificar_erro_cancelamento(exc)
        if estado == "CONSULTAR_409":
            try:
                cancelado_ext, status_ext, bruto = _consultar_cancelado_externo(
                    envio, oficina_resolvida, consultor
                )
            except Exception as exc_consulta:
                evidencia = nova_evidencia(
                    "PENDENTE_CONCILIACAO",
                    detalhe=f"409 do provedor e consulta falhou: {exc_consulta}",
                    status_http=getattr(exc, "status", None),
                    origem="CONSULTA",
                )
                _registrar_evidencia_cancelamento(envio, evidencia)
                return montar_resultado(
                    "PENDENTE_CONCILIACAO",
                    detalhe="Cancelamento pendente de conciliacao; nao repita a solicitacao.",
                )
            if cancelado_ext:
                evidencia = nova_evidencia(
                    "CONFIRMADO",
                    detalhe=f"Remessa ja cancelada no provedor ({status_ext}).",
                    origem="CONSULTA",
                )
                _registrar_evidencia_cancelamento(envio, evidencia, cancelado=True)
                _avancar_operacao_cancelada(envio)
                return montar_resultado(
                    "CONFIRMADO",
                    detalhe="Cancelamento ja confirmado pelo provedor.",
                    externo=bruto,
                    cancelado_em=_agora(),
                )
            estado = "NAO_PERMITIDO"
            evidencia = nova_evidencia(
                estado,
                detalhe=str(exc),
                status_http=getattr(exc, "status", None),
                origem="CONSULTA",
            )
            _registrar_evidencia_cancelamento(envio, evidencia)
            return montar_resultado(estado, detalhe=str(exc), externo=bruto)
        evidencia = nova_evidencia(
            estado,
            detalhe=str(exc),
            status_http=getattr(exc, "status", None),
            origem="PROVEDOR",
        )
        _registrar_evidencia_cancelamento(envio, evidencia)
        rotulos = {
            "PENDENTE_CONCILIACAO": "Cancelamento pendente de conciliacao; nao repita a solicitacao.",
            "NAO_PERMITIDO": "Cancelamento nao permitido pelo provedor para esta remessa.",
        }
        return montar_resultado(
            estado,
            detalhe=rotulos.get(estado, str(exc)),
        )

    externo = dict(externo or {}) if isinstance(externo, dict) else {}
    confirmado = externo.get("canceled") is True or str(
        externo.get("status") or ""
    ).strip().upper() == "CANCELADO"
    if not confirmado:
        evidencia = nova_evidencia(
            "RECUSADO",
            detalhe="Provedor nao confirmou o cancelamento.",
            origem="PROVEDOR",
        )
        _registrar_evidencia_cancelamento(envio, evidencia)
        return montar_resultado(
            "RECUSADO",
            detalhe="Provedor nao confirmou o cancelamento.",
            externo=externo,
        )
    evidencia = nova_evidencia(
        "CONFIRMADO",
        detalhe="Cancelamento confirmado pelo provedor.",
        origem="PROVEDOR",
    )
    _registrar_evidencia_cancelamento(envio, evidencia, cancelado=True)
    _avancar_operacao_cancelada(envio)
    return montar_resultado(
        "CONFIRMADO",
        detalhe="Cancelamento confirmado pelo provedor.",
        externo=externo,
        cancelado_em=str(externo.get("cancelado_em") or _agora()),
    )
