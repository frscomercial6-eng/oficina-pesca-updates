# -*- coding: utf-8 -*-
"""Regras de negócio de O.S. isoladas da interface gráfica."""

from __future__ import annotations

import calendar
import json
import re
import uuid
from datetime import datetime
from typing import Any

from config import enviar_registro_os_central_silencioso, get_db_connection, get_logger
from core.financeiro.calculos import OSCalculator
from core.logistica import acesso as _acesso_logistica
from core.logistica.repository import atualizar_envio
from core.os_repository import salvar_orcamento_aguardo_oficial
from status_os import STATUS_ORCAMENTO, normalizar_status_orcamento

logger = get_logger()


def _subtotal_equipamento_payload(equipamento: dict[str, Any]) -> float:
    itens_ativos: list[float] = []
    for item in (equipamento.get("itens") or []):
        if not isinstance(item, (list, tuple)) or len(item) < 4:
            continue
        status_item = str(item[4] if len(item) > 4 else "ATIVO").strip().upper()
        if status_item == "REPROVADO":
            continue
        itens_ativos.append(float(item[3] or 0))

    return OSCalculator.calcular_total(
        itens=itens_ativos,
        desconto=equipamento.get("desconto", 0),
        frete=equipamento.get("frete", 0),
        adicional=equipamento.get("opcional", 0),
    )


def montar_payload_os(
    os_id: int,
    cliente: str,
    telefone: str,
    endereco: str,
    equipamentos: list[dict[str, Any]],
    status: str = STATUS_ORCAMENTO,
    forma_pagamento: str | None = None,
    sinal_efetivo: float | None = None,
    metodo_pagamento: str | None = None,
) -> dict[str, Any]:
    """Monta o payload completo de uma O.S. sem depender da interface."""
    cliente_final = str(cliente or "").strip().upper()
    telefone_final = str(telefone or "").strip()
    endereco_final = str(endereco or "").strip()
    equipamentos_validos = [
        eq for eq in (equipamentos or [])
        if isinstance(eq, dict) and (eq.get("equipamento") or eq.get("defeito") or eq.get("itens"))
    ]

    if not cliente_final:
        cliente_final = "CLIENTE NÃO INFORMADO"

    itens_flat: list[list[str]] = []
    total_os = 0.0
    for eq in equipamentos_validos:
        total_os += _subtotal_equipamento_payload(eq)
        for item in eq.get("itens") or []:
            if isinstance(item, (list, tuple)) and len(item) >= 4:
                status_item = str(item[4] if len(item) > 4 else "ATIVO").strip().upper()
                itens_flat.append([str(item[0]), str(item[1]), str(item[2]), str(item[3]), status_item])

    primeiro_item = equipamentos_validos[0] if equipamentos_validos else {}
    resumo_equipamento_defeito = f"{str(primeiro_item.get('equipamento', '') or '').strip().upper()} - {str(primeiro_item.get('defeito', '') or '').strip().upper()}".strip(" -")
    status_final = normalizar_status_orcamento(status)

    forma_normalizada = str(forma_pagamento or "").strip().lower()
    if sinal_efetivo is not None:
        sinal = float(sinal_efetivo)
    elif status_final != "APROVADO":
        sinal = 0.0
    elif forma_normalizada in {"100%_total", "100_total", "100%"}:
        sinal = float(total_os)
    elif forma_normalizada == "vista":
        sinal = OSCalculator.calcular_sinal(total_os)
    else:
        sinal = OSCalculator.calcular_sinal_por_forma(total_os, forma_pagamento)
    saldo = float(total_os - sinal)

    return {
        "cliente": cliente_final,
        "telefone_cliente_whatsapp": telefone_final,
        "equipamento": primeiro_item.get("equipamento", ""),
        "defeito": primeiro_item.get("defeito", ""),
        "resumo_equipamento_defeito": resumo_equipamento_defeito,
        "total": total_os,
        "status": status_final,
        "data": datetime.now().strftime("%d/%m/%Y"),
        "itens_json": json.dumps(itens_flat),
        "dados_adicionais": json.dumps({
            "modo_os_por_cliente": True,
            "cliente_telefone": telefone_final,
            "cliente_endereco": endereco_final,
            "resumo_equipamento_defeito": resumo_equipamento_defeito,
            "equipamentos": equipamentos_validos,
            "equipamento_ativo_idx": None,
            "historico_itens_reprovados": [],
            "opcional": float(primeiro_item.get("opcional", 0.0)),
            "frete": float(primeiro_item.get("frete", 0.0)),
            "desconto": float(primeiro_item.get("desconto", 0.0)),
            "prazo": str(primeiro_item.get("prazo", "7 dias úteis")),
            "obs": str(primeiro_item.get("obs", "")),
            "forma_de_pagamento": forma_pagamento,
        }),
        "sinal": sinal,
        "saldo": saldo,
        "metodo_pagamento": metodo_pagamento,
    }


def salvar_os_completa(
    os_id: int,
    cliente: str,
    telefone: str,
    endereco: str,
    equipamentos: list[dict[str, Any]],
    status: str = STATUS_ORCAMENTO,
    forma_pagamento: str | None = None,
    metodo_pagamento: str | None = None,
    on_save_callback=None,
    pagamentos: list[tuple[str, float]] | None = None,
    cursor=None,
    sinal_efetivo: float | None = None,
    operation_id: str | None = None,
    recalcular_saldo: bool = False,
    logistica_revision_esperada: str | None = None,
    logistica_role: str | None = None,
    logistica_usuario: str | None = None,
) -> dict[str, Any]:
    """Salva uma O.S. completa usando a camada de serviço isolada."""
    if logistica_role is not None:
        if not _acesso_logistica.pode_acessar_logistica(logistica_role):
            raise _acesso_logistica.LicencaLogisticaInativa()

    if logistica_revision_esperada is not None:
        _validar_revisao_logistica_os(os_id, logistica_revision_esperada, cursor=cursor)

    dados = montar_payload_os(
        os_id=os_id,
        cliente=cliente,
        telefone=telefone,
        endereco=endereco,
        equipamentos=equipamentos,
        status=status,
        forma_pagamento=forma_pagamento,
        metodo_pagamento=metodo_pagamento,
        sinal_efetivo=sinal_efetivo,
    )

    # Garante revisão de logística nos dados adicionais (controle otimista)
    try:
        adicionais = json.loads(dados.get("dados_adicionais") or "{}")
    except Exception:
        adicionais = {}
    if not adicionais.get("logistica_revision"):
        adicionais["logistica_revision"] = uuid.uuid4().hex
    dados["dados_adicionais"] = json.dumps(adicionais, ensure_ascii=False)

    valor_recebido = 0.0
    forma_normalizada = str(forma_pagamento or "").strip().lower()
    if forma_normalizada in {"100%_total", "100_total", "100%"}:
        valor_recebido = float(dados["total"])
    elif forma_normalizada == "vista":
        valor_recebido = float(dados["sinal"])
    elif forma_normalizada not in {"100%_entrega", "entrega"}:
        valor_recebido = float(dados["sinal"])

    salvar_orcamento_aguardo_oficial(
        os_id,
        dados,
        sinal=dados["sinal"],
        saldo=dados["saldo"],
        pagamentos=pagamentos,
        valor_recebido=valor_recebido,
        cursor=cursor,
        recalcular_saldo=recalcular_saldo,
        operation_id=operation_id,
    )

    _atualizar_envios_logistica_os(os_id, equipamentos, cursor=cursor)

    try:
        enviar_registro_os_central_silencioso(
            {
                "id": int(os_id),
                "cliente": dados["cliente"],
                "status": dados["status"],
                "total": float(dados["total"]),
            },
            operacao="upsert",
        )
    except Exception:
        logger.exception("Falha ao enfileirar sincronização central da O.S. %s.", os_id)

    if callable(on_save_callback):
        on_save_callback()

    return dados


def _validar_revisao_logistica_os(
    os_id: int, revision_esperada: str, cursor: Any | None = None
) -> None:
    """Valida que a revisão de logística da O.S. ainda corresponde à esperada."""
    import json as _json

    def _ler_revisao(conn) -> str:
        cur = conn.cursor()
        cur.execute(
            "SELECT dados_adicionais FROM orcamentos_aguardo WHERE id = ?",
            (int(os_id),),
        )
        row = cur.fetchone()
        if not row or not row[0]:
            return ""
        try:
            adicionais = _json.loads(row[0])
        except Exception:
            return ""
        return str(adicionais.get("logistica_revision") or "")

    if cursor is not None:
        revisao_atual = _ler_revisao(cursor.connection)
    else:
        with get_db_connection() as conn:
            revisao_atual = _ler_revisao(conn)

    if str(revisao_atual or "") != str(revision_esperada or ""):
        raise ValueError(
            "outra janela modificou a O.S. durante a contratação. "
            "Recarregue os dados antes de ajustar o frete."
        )


def _atualizar_envios_logistica_os(
    os_id: int, equipamentos: list[dict[str, Any]], cursor: Any | None = None
) -> None:
    """Atualiza valor_cobrado_cliente e resultado_frete nos envios vinculados."""
    for eq in (equipamentos or []):
        if not isinstance(eq, dict):
            continue
        envio_id = eq.get("logistica_envio_id")
        valor_repassado = eq.get("logistica_valor_repassado")
        if envio_id is None or valor_repassado is None:
            continue
        try:
            valor_repassado_float = float(valor_repassado or 0)
        except (TypeError, ValueError):
            continue

        custo_real = 0.0
        estado_custo = "NAO_INFORMADO"
        try:
            if cursor is not None:
                cur = cursor.connection.cursor()
                cur.execute(
                    "SELECT custo_real_transportadora, custo_confirmado_estado FROM envios WHERE id = ?",
                    (int(envio_id),),
                )
                row = cur.fetchone()
            else:
                with get_db_connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT custo_real_transportadora, custo_confirmado_estado FROM envios WHERE id = ?",
                        (int(envio_id),),
                    )
                    row = cur.fetchone()
            if row:
                custo_real = float(row[0] or 0) if row[0] is not None else 0.0
                estado_custo = str(row[1] or "NAO_INFORMADO").upper()
        except Exception:
            pass

        resultado_frete = 0.0
        if estado_custo == "CONFIRMADO":
            resultado_frete = valor_repassado_float - custo_real

        atualizar_envio(
            int(envio_id),
            {
                "valor_cobrado_cliente": valor_repassado_float,
                "valor_repassado_cliente": valor_repassado_float,
                "resultado_frete": resultado_frete,
            },
        )


def _adicionar_meses(data_str: str, meses: int) -> str:
    """Adiciona N meses a uma data no formato YYYY-MM-DD, respeitando fim de mes."""
    try:
        ano, mes, dia = (int(x) for x in data_str.split("-"))
    except Exception:
        return data_str
    total_meses = ano * 12 + (mes - 1) + meses
    novo_ano = total_meses // 12
    novo_mes = total_meses % 12 + 1
    ultimo_dia = calendar.monthrange(novo_ano, novo_mes)[1]
    novo_dia = min(dia, ultimo_dia)
    return f"{novo_ano:04d}-{novo_mes:02d}-{novo_dia:02d}"


def calcular_proxima_revisao_mp(tipo_intervalo: str, meses: int | None, data_str: str) -> str | None:
    """Calcula a proxima data de revisao de manutencao preventiva."""
    if not data_str:
        return None
    tipo = (tipo_intervalo or "").strip().lower()
    if tipo == "sem_recomendacao":
        return None
    if tipo == "personalizado":
        if not meses:
            return None
        n_meses = int(meses)
    elif tipo == "12_meses":
        n_meses = 12
    elif tipo == "6_meses":
        n_meses = 6
    elif tipo == "3_meses":
        n_meses = 3
    else:
        return None
    try:
        dia, mes, ano = (int(x) for x in data_str.split("/"))
        data_iso = f"{ano:04d}-{mes:02d}-{dia:02d}"
    except Exception:
        return None
    proximo_iso = _adicionar_meses(data_iso, n_meses)
    try:
        ano_p, mes_p, dia_p = (int(x) for x in proximo_iso.split("-"))
        return f"{dia_p:02d}/{mes_p:02d}/{ano_p:04d}"
    except Exception:
        return None


def validar_sinal_manual(os_id: int, sinal_str: str, total: float) -> float:
    """Valida o sinal manual informado pelo usuario para uma O.S."""
    try:
        sinal = float(str(sinal_str or "").replace(",", ".").strip())
    except Exception:
        raise ValueError("Sinal invalido.")
    if sinal <= 0:
        raise ValueError("O sinal deve ser maior que zero.")
    if sinal > total:
        raise ValueError("O sinal nao pode exceder o valor total da O.S.")
    # Valida contra o saldo devido (total menos sinal ja registrado)
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT sinal FROM orcamentos_aguardo WHERE id = ?", (int(os_id),))
            row = cursor.fetchone()
            sinal_existente = float(row[0] or 0.0) if row else 0.0
    except Exception:
        sinal_existente = 0.0
    saldo_devido = total - sinal_existente
    if sinal > saldo_devido:
        raise ValueError("O sinal nao pode exceder o saldo devido da O.S.")
    return sinal
