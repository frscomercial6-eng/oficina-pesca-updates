# -*- coding: utf-8 -*-
"""Regras de negócio de gestão de O.S. isoladas da interface gráfica."""

from __future__ import annotations

import json
from typing import Any

from core.gestao_os_repository import (
    alterar_status_orcamento,
    arquivar_orcamento_gestao as _arquivar_orcamento_gestao,
    buscar_dados_orcamento,
    listar_orcamentos_para_gestao,
)


def listar_orcamentos_gestao() -> list[tuple[Any, ...]]:
    return listar_orcamentos_para_gestao()


def mudar_status_orcamento(os_id: int, novo_status: str) -> None:
    """Altera o status de um orcamento/O.S. com protecao de fluxo (Fase 6P).

    Transicoes oficiais nao podem ser contornadas pela alteracao generica:
    - APROVADO: bloqueado. A aprovacao exige o fluxo oficial da tela de O.S.
      (dialogo de pagamento, lancamento financeiro, historico APROVACAO,
      encerramento do ciclo e reversao do abandono na mesma transacao).
    - FINALIZADO: bloqueado neste caminho generico. A finalizacao oficial
      registra historico FINALIZACAO e inicia o acompanhamento na mesma TX.
    - REPROVADO: executado pelas regras oficiais transacionais (status +
      historico REPROVACAO + acompanhamento de abandono + ciclo REPROVADO).

    Demais status preservam o comportamento generico existente.
    """
    from status_os import normalizar_status_orcamento

    status_norm = normalizar_status_orcamento(str(novo_status or ""))
    status_up = str(status_norm or novo_status or "").strip().upper()

    if status_up == "APROVADO":
        raise ValueError(
            "Aprovacao bloqueada neste caminho: use o fluxo oficial de "
            "aprovacao da O.S. (tela de O.S.), que lanca o financeiro e "
            "encerra/reverte os ciclos na mesma transacao."
        )
    if status_up == "FINALIZADO":
        raise ValueError(
            "Finalizacao bloqueada neste caminho: use o fluxo oficial de "
            "finalizacao, que registra o historico e inicia o acompanhamento "
            "de abandono na mesma transacao."
        )
    if status_up == "REPROVADO":
        _reprovar_orcamento_oficial(int(os_id))
        return

    alterar_status_orcamento(os_id, novo_status)


def _reprovar_orcamento_oficial(os_id: int) -> None:
    """Reprovacao transacional oficial pelo caminho de gestao (Fase 6P).

    Mesmas regras de `tela_os.clicar_reprovado`: status REPROVADO +
    historico REPROVACAO + ciclo de orcamento REPROVADO e, se o equipamento
    nao tiver saido/entregue, criacao do acompanhamento de abandono
    (origem ORCAMENTO_REPROVADO), tudo na mesma transacao.
    """
    from config import get_db_connection
    from core.acompanhamento_os_service import (
        criar_acompanhamento_os_a_partir_orcamento,
        encerrar_ciclo_orcamento,
        garantir_tabelas_acompanhamento,
    )
    from core.os_repository import registrar_historico_os

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        try:
            cursor.execute(
                "SELECT status, cliente, telefone_cliente_whatsapp "
                "FROM orcamentos_aguardo WHERE id = ?",
                (int(os_id),),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError(f"O.S. {os_id} nao encontrada para reprovar.")
            status_anterior = str(row[0] or "")
            cliente_os = str(row[1] or "")
            telefone_os = str(row[2] or "")

            status_entrega = ""
            data_entrega = ""
            try:
                cursor.execute(
                    "SELECT status_entrega, data_entrega "
                    "FROM orcamentos_aguardo WHERE id = ?",
                    (int(os_id),),
                )
                row_entrega = cursor.fetchone()
                if row_entrega:
                    status_entrega = str(row_entrega[0] or "").strip().upper()
                    data_entrega = str(row_entrega[1] or "").strip()
            except Exception:
                status_entrega = ""
                data_entrega = ""

            cursor.execute(
                "UPDATE orcamentos_aguardo SET status = 'REPROVADO' WHERE id = ?",
                (int(os_id),),
            )
            registrar_historico_os(
                os_id=int(os_id),
                status_novo="REPROVADO",
                acao="REPROVACAO",
                usuario=None,
                status_anterior=status_anterior,
                detalhes="Orcamento reprovado pelo cliente (gestao)",
                cursor=cursor,
                raise_on_error=True,
            )
            if status_entrega not in ("ENTREGUE", "DEVOLVIDA") and not data_entrega:
                garantir_tabelas_acompanhamento(cursor)
                criar_acompanhamento_os_a_partir_orcamento(
                    os_id=int(os_id),
                    cliente=cliente_os,
                    telefone=telefone_os,
                    origem_ciclo="ORCAMENTO_REPROVADO",
                    orcamento_id=int(os_id),
                    documento_tipo="ORCAMENTO",
                    usuario=None,
                    cursor=cursor,
                )
                encerrar_ciclo_orcamento(
                    int(os_id),
                    situacao="REPROVADO",
                    usuario=None,
                    cursor=cursor,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def arquivar_orcamento_gestao(os_id: int, usuario: str = "") -> int:
    return _arquivar_orcamento_gestao(os_id, usuario=usuario)


def carregar_dados_orcamento(os_id: int) -> dict[str, Any] | None:
    registro = buscar_dados_orcamento(os_id)
    if not registro:
        return None

    try:
        dados_adicionais = json.loads(registro[10] or "{}")
    except Exception:
        dados_adicionais = {}

    equipamento = str(registro[2] or "").strip()
    defeito = str(registro[3] or "").strip()
    resumo = " - ".join(p for p in (equipamento, defeito) if p)

    return {
        "id": registro[0],
        "cliente": registro[1],
        "equipamento": equipamento,
        "defeito": defeito,
        "valor_total": registro[4],
        "sinal": registro[5],
        "saldo": registro[6],
        "status": registro[7],
        "data": registro[8],
        "itens_detalhes": registro[9] or "",
        "resumo_equipamento_defeito": resumo,
        "dados_adicionais": dados_adicionais,
    }
