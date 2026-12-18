# -*- coding: utf-8 -*-
"""Persistência de dados financeiros isolada da interface gráfica."""

from __future__ import annotations

from datetime import datetime
import math
import re
import sqlite3
from typing import Any

from config import get_db_connection


def _normalizar_data_iso(valor: Any) -> str:
    """Normaliza datas de filtro para o formato ISO (YYYY-MM-DD).

    Aceita tanto o formato brasileiro (DD/MM/AAAA) quanto ISO (AAAA-MM-DD),
    pois o banco armazena as datas do fluxo de caixa como DD/MM/AAAA e as
    telas podem enviar filtros em qualquer um dos dois formatos.
    """
    txt = str(valor or "").strip()
    if not txt or txt.upper() == "VAZIO":
        return ""
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", txt)
    if m:
        dia, mes, ano = m.groups()
        return f"{int(ano):04d}-{int(mes):02d}-{int(dia):02d}"
    return txt[:10]


def _expressao_data_sql(coluna: str = "data") -> str:
    """Expressão SQL que converte a data armazenada (DD/MM/AAAA ou ISO) em data ISO comparável."""
    return (
        f"COALESCE("
        f"CASE WHEN substr({coluna}, 3, 1) = '/' AND length({coluna}) >= 10 "
        f"THEN date(substr({coluna}, 7, 4) || '-' || substr({coluna}, 4, 2) || '-' || substr({coluna}, 1, 2)) END, "
        f"date({coluna}))"
    )


def listar_lancamentos_financeiro(data_inicio: str, data_fim: str, busca: str = "") -> tuple[list[tuple[Any, ...]], float, list[tuple[str, float]]]:
    """Retorna lançamentos, saldo e resumo por método de pagamento.

    O filtro de período aceita datas em DD/MM/AAAA ou AAAA-MM-DD e compara
    corretamente com as datas gravadas no banco (armazenadas como DD/MM/AAAA).
    """
    d_ini = _normalizar_data_iso(data_inicio)
    d_fim = _normalizar_data_iso(data_fim)
    if not d_ini or not d_fim:
        raise sqlite3.Error("Período inválido para consulta do fluxo de caixa.")

    data_sql = _expressao_data_sql("data")
    where = [f"{data_sql} BETWEEN date(?) AND date(?)"]
    params: list[Any] = [d_ini, d_fim]

    termo = str(busca or "").strip().upper()
    if termo:
        where.append(
            "(UPPER(COALESCE(descricao, '')) LIKE ? "
            "OR UPPER(COALESCE(categoria, '')) LIKE ? "
            "OR UPPER(COALESCE(metodo_pagamento, '')) LIKE ?)"
        )
        like = f"%{termo}%"
        params.extend([like, like, like])

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT id, data, descricao, tipo, valor, COALESCE(categoria, 'GERAL'), COALESCE(metodo_pagamento, '-')
            FROM fluxo_caixa
            WHERE {' AND '.join(where)}
            ORDER BY id DESC
            """,
            tuple(params),
        )
        registros = cursor.fetchall()

        cursor.execute(
            "SELECT COALESCE(SUM(CASE WHEN UPPER(tipo)='ENTRADA' THEN valor ELSE -valor END), 0) FROM fluxo_caixa"
        )
        saldo_total = float(cursor.fetchone()[0] or 0.0)

        cursor.execute(
            """
            SELECT UPPER(COALESCE(metodo_pagamento, '-')), COALESCE(SUM(valor), 0)
            FROM fluxo_caixa
            GROUP BY UPPER(COALESCE(metodo_pagamento, '-'))
            ORDER BY 1
            """
        )
        pagamentos = cursor.fetchall()

    return registros, saldo_total, pagamentos


def inserir_lancamento_financeiro(data: str, descricao: str, tipo: str, valor: float, categoria: str, metodo_pagamento: str) -> None:
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) VALUES (?, ?, ?, ?, ?, ?)",
            (data, descricao, tipo, valor, categoria, metodo_pagamento),
        )
        conn.commit()


def _valor_em_centavos(valor: Any) -> int:
    try:
        valor_float = float(valor)
    except (TypeError, ValueError) as exc:
        raise ValueError("Valor financeiro inválido.") from exc
    if not math.isfinite(valor_float):
        raise ValueError("Valor financeiro inválido.")
    return int(round(valor_float * 100))


def _pagamentos_os(cursor, os_id: int, etapa: str | None = None) -> list[tuple[Any, ...]]:
    prefixo_os = f"O.S. {int(os_id)} - %"
    prefixo_sinal = f"SINAL O.S. {int(os_id)} - %"
    prefixo_entrega = f"ENTREGA O.S. {int(os_id)} - %"
    filtros = {
        "APROVACAO": "(descricao LIKE ? OR descricao LIKE ?)",
        "ENTREGA": "descricao LIKE ?",
    }
    if etapa:
        etapa_normalizada = str(etapa).strip().upper()
        if etapa_normalizada not in filtros:
            raise ValueError(f"Etapa financeira inválida: {etapa}")
        prefixos = (
            (prefixo_os, prefixo_sinal)
            if etapa_normalizada == "APROVACAO"
            else (prefixo_entrega,)
        )
        where_etapa = filtros[etapa_normalizada]
        cursor.execute(
            f"""
            SELECT id, descricao, valor, metodo_pagamento
            FROM fluxo_caixa
            WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA'
              AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO')
              AND {where_etapa}
            ORDER BY id
            """,
            prefixos,
        )
    else:
        cursor.execute(
            """
            SELECT id, descricao, valor, metodo_pagamento
            FROM fluxo_caixa
            WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA'
              AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO')
              AND (descricao LIKE ? OR descricao LIKE ? OR descricao LIKE ?)
            ORDER BY id
            """,
            (prefixo_os, prefixo_sinal, prefixo_entrega),
        )
    return cursor.fetchall()


def obter_total_recebido_os(cursor, os_id: int) -> int:
    """Retorna em centavos o total de entradas já relacionadas à O.S."""
    return sum(_valor_em_centavos(registro[2]) for registro in _pagamentos_os(cursor, os_id))


def registrar_recebimentos_os(
    cursor,
    os_id: int,
    cliente: str,
    pagamentos: list[tuple[str, Any]],
    valor_esperado: Any,
    etapa: str,
    data: str,
    operation_id: str | None = None,
) -> bool:
    """Registra parcelas de uma etapa da O.S. como uma operação idempotente."""
    etapa_normalizada = str(etapa or "").strip().upper()
    if etapa_normalizada not in {"APROVACAO", "ENTREGA"}:
        raise ValueError(f"Etapa financeira inválida: {etapa}")

    esperado_centavos = _valor_em_centavos(valor_esperado)
    parcelas = []
    metodos_validos = {"PIX", "DINHEIRO", "CARTAO", "CARTÃO"}
    for metodo, valor in pagamentos:
        metodo_normalizado = str(metodo or "").strip().upper()
        valor_centavos = _valor_em_centavos(valor)
        if metodo_normalizado not in metodos_validos:
            raise ValueError(f"Forma de pagamento inválida: {metodo}")
        if valor_centavos <= 0:
            raise ValueError("Cada parcela deve ter valor maior que zero.")
        parcelas.append((metodo_normalizado, valor_centavos))

    if esperado_centavos <= 0:
        if parcelas:
            raise ValueError("Não há valor pendente para registrar.")
        return False
    if not parcelas or sum(valor for _, valor in parcelas) != esperado_centavos:
        raise ValueError("A soma dos pagamentos não corresponde ao valor esperado.")

    # Idempotência por operation_id: se já existe operação com este UUID, não duplica
    if operation_id:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS operacoes_recebimento_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                os_id INTEGER NOT NULL,
                etapa TEXT NOT NULL,
                operation_id TEXT NOT NULL UNIQUE,
                valor_total_cents INTEGER NOT NULL,
                data_registro TEXT NOT NULL
            )
            """
        )
        cursor.execute(
            "SELECT os_id, etapa, valor_total_cents FROM operacoes_recebimento_os WHERE operation_id = ?",
            (str(operation_id),),
        )
        row = cursor.fetchone()
        if row:
            existing_os_id, existing_etapa, existing_valor = row
            if (int(existing_os_id) == int(os_id)
                    and str(existing_etapa).upper() == etapa_normalizada
                    and int(existing_valor) == esperado_centavos):
                return False
            raise ValueError("UUID reutilizado com parâmetros divergentes.")
        # Novo operation_id: prossegue com o registro
    else:
        existentes = _pagamentos_os(cursor, os_id, etapa_normalizada)
        if existentes:
            total_existente = sum(_valor_em_centavos(registro[2]) for registro in existentes)
            if total_existente == esperado_centavos:
                return False
            raise sqlite3.Error(
                f"A O.S. {int(os_id)} já possui recebimentos parciais nesta etapa "
                f"(R$ {total_existente / 100:.2f}); confira o histórico antes de reprocessar."
            )

    prefixo = f"O.S. {int(os_id)} - {str(cliente or '').strip()}"
    if etapa_normalizada == "ENTREGA":
        prefixo = f"ENTREGA {prefixo}"
    else:
        cursor.execute(
            "SELECT COUNT(*) FROM fluxo_caixa WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA' "
            "AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO') "
            "AND descricao LIKE ?",
            (f"SINAL O.S. {int(os_id)} - %",),
        )
        if int(cursor.fetchone()[0] or 0):
            prefixo = f"SINAL {prefixo}"

    cursor.execute("SAVEPOINT receber_parcelas")
    try:
        for metodo, valor_centavos in parcelas:
            descricao = f"{prefixo} [{etapa_normalizada}] [{metodo}]"
            cursor.execute(
                """
                INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
                VALUES (?, ?, 'ENTRADA', ?, 'ORDEM DE SERVICO', ?)
                """,
                (data, descricao, valor_centavos / 100, metodo),
            )
    except Exception:
        cursor.execute("ROLLBACK TO receber_parcelas")
        raise

    if operation_id:
        cursor.execute(
            """
            INSERT INTO operacoes_recebimento_os
            (os_id, etapa, operation_id, valor_total_cents, data_registro)
            VALUES (?, ?, ?, ?, ?)
            """,
            (int(os_id), etapa_normalizada, str(operation_id), esperado_centavos, data),
        )

    return True


def editar_lancamento_financeiro(lancamento_id: int, descricao: str, valor: float, categoria: str, metodo_pagamento: str) -> None:
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE fluxo_caixa SET descricao = ?, valor = ?, categoria = ?, metodo_pagamento = ? WHERE id = ?",
            (descricao, valor, categoria, metodo_pagamento, lancamento_id),
        )
        conn.commit()


def _guarda_aprovacao_legada(descricao, tipo, categoria, valor, metodo_pagamento):
    """Reconstrói a guarda determinística de um lançamento legado de aprovação.

    Retorna ``(operation_id, os_id, valor_cents)`` apenas para descrições no
    formato exato gerado por ``FrmOS._lancar_financeiro_pos_aprovacao``
    (``O.S. {id} - ... (100% TOTAL)`` ou ``SINAL O.S. {id} - ... (50% ENTRADA)``,
    ENTRADA de O.S.); qualquer outro lançamento retorna ``None`` e nenhuma
    guarda é tocada.
    """
    if str(tipo or "").strip().upper() != "ENTRADA":
        return None
    if str(categoria or "").strip().upper() not in ("ORDEM DE SERVICO", "ORDEM DE SERVIÇO"):
        return None
    match = re.fullmatch(
        r"(SINAL )?O\.S\. (\d+) - .* \((100% TOTAL|50% ENTRADA)\)",
        str(descricao or "").strip(),
    )
    if not match:
        return None
    prefixo_sinal, os_id_texto, sufixo = match.groups()
    if sufixo == "100% TOTAL":
        if prefixo_sinal:
            return None
        forma = "100%_total"
    elif prefixo_sinal:
        forma = "50%_sinal"
    else:
        return None
    try:
        valor_cents = _valor_em_centavos(valor)
    except ValueError:
        return None
    if valor_cents <= 0:
        return None
    os_id = int(os_id_texto)
    metodo_norm = str(metodo_pagamento or "PIX").strip().upper()
    operation_id = f"aprovacao-os-{os_id}-{forma}-{valor_cents}-{metodo_norm}"
    return operation_id, os_id, valor_cents


def excluir_lancamento_financeiro(lancamento_id: int, usuario: str = "") -> None:
    """Exclui somente o lançamento selecionado e registra seus dados no histórico."""
    try:
        lancamento_id = int(lancamento_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("Identificador de lançamento inválido.") from exc

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        try:
            cursor.execute(
                """
                SELECT data, descricao, tipo, valor, categoria, metodo_pagamento
                FROM fluxo_caixa
                WHERE id = ?
                """,
                (lancamento_id,),
            )
            registro = cursor.fetchone()
            if registro is None:
                raise sqlite3.Error("Lançamento não encontrado.")

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS historico_exclusoes_fluxo_caixa (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lancamento_id INTEGER NOT NULL,
                    data_exclusao TEXT NOT NULL,
                    usuario TEXT,
                    data TEXT,
                    descricao TEXT,
                    tipo TEXT,
                    valor REAL,
                    categoria TEXT,
                    metodo_pagamento TEXT
                )
                """
            )
            cursor.execute(
                """
                INSERT INTO historico_exclusoes_fluxo_caixa
                (lancamento_id, data_exclusao, usuario, data, descricao, tipo, valor, categoria, metodo_pagamento)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lancamento_id,
                    datetime.now().isoformat(timespec="seconds"),
                    str(usuario or ""),
                    *registro,
                ),
            )
            guarda = _guarda_aprovacao_legada(registro[1], registro[2], registro[4], registro[3], registro[5])
            if guarda is not None:
                operation_id, os_id_guarda, valor_cents = guarda
                tabela_guarda = cursor.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operacoes_recebimento_os'"
                ).fetchone()
                if tabela_guarda:
                    cursor.execute(
                        """
                        DELETE FROM operacoes_recebimento_os
                        WHERE operation_id = ? AND os_id = ? AND etapa = 'APROVACAO'
                          AND valor_total_cents = ?
                        """,
                        (operation_id, os_id_guarda, valor_cents),
                    )
            cursor.execute("DELETE FROM fluxo_caixa WHERE id = ?", (lancamento_id,))
            if cursor.rowcount != 1:
                raise sqlite3.Error("O lançamento selecionado não foi excluído.")
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def estornar_lancamento_financeiro(lancamento_id: int) -> None:
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT data, descricao, tipo, valor, categoria, metodo_pagamento FROM fluxo_caixa WHERE id = ?", (lancamento_id,))
        reg = cursor.fetchone()
        if not reg:
            raise sqlite3.Error("Lançamento não encontrado")
        data, descricao, tipo, valor, categoria, metodo_pagamento = reg
        tipo_oposto = "SAIDA" if str(tipo).upper() == "ENTRADA" else "ENTRADA"
        cursor.execute(
            "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) VALUES (?, ?, ?, ?, ?, ?)",
            (data, f"ESTORNO: {descricao}", tipo_oposto, float(valor), categoria, metodo_pagamento),
        )
        conn.commit()
