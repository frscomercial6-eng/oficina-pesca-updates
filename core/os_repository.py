# -*- coding: utf-8 -*-
"""Persistência de O.S. e orçamentos isolada da interface gráfica."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from config import get_db_connection, get_logger
from reforma_tributaria import garantir_estrutura_reforma_tributaria
from status_os import STATUS_AGUARDANDO_ORCAMENTO, STATUS_ORCAMENTO, normalizar_status_orcamento

logger = get_logger()


def _colunas_tabela(cursor, tabela: str) -> set[str]:
    try:
        cursor.execute(f"PRAGMA table_info({tabela})")
        return {row[1] for row in cursor.fetchall()}
    except Exception:
        return set()


def _garantir_tabela_historico_os(cursor) -> None:
    """Garante a existência da tabela historico_os antes de inserir eventos."""
    try:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS historico_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                os_id INTEGER NOT NULL,
                status_anterior TEXT,
                status_novo TEXT NOT NULL,
                acao TEXT NOT NULL,
                usuario TEXT,
                data_hora TEXT NOT NULL,
                detalhes TEXT,
                dados_adicionais TEXT,
                manutencao_preventiva TEXT,
                documento_tipo TEXT,
                ciclo_id INTEGER
            )
            """
        )
        # Fase 6R: identificacao do ciclo de acompanhamento de abandono
        # vinculado ao evento (aditivo; bancos existentes preservados).
        colunas_hist = _colunas_tabela(cursor, "historico_os")
        if colunas_hist and "ciclo_id" not in colunas_hist:
            cursor.execute(
                "ALTER TABLE historico_os ADD COLUMN ciclo_id INTEGER"
            )
    except Exception:
        logger.exception("Falha ao garantir tabela historico_os.")


def obter_proximo_numero_orcamento_oficial() -> int:
    """Fonte única oficial da O.S. para sequência de numeração de orçamento."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT valor FROM configuracoes WHERE chave = 'ultimo_orcamento'")
            res = cursor.fetchone()
            ultimo_config = int(res[0] or 0) if res else 0
            cursor.execute("SELECT COALESCE(MAX(id), 0) FROM orcamentos_aguardo")
            ultimo_banco = int((cursor.fetchone() or [0])[0] or 0)
        return max(ultimo_config, ultimo_banco, 500) + 1
    except Exception as e:
        logger.exception("Erro ao carregar próximo número oficial de orçamento: %s", e)
        return 501


def salvar_orcamento_aguardo_oficial(
    os_id: int,
    dados: dict[str, Any],
    sinal: float = 0.0,
    saldo: float = 0.0,
    pagamentos: list[tuple[str, float]] | None = None,
    valor_recebido: float = 0.0,
    cursor=None,
    recalcular_saldo: bool = False,
    operation_id: str | None = None,
) -> None:
    """Persistência oficial de O.S. usada pela tela e por fluxos rápidos do PDV."""
    if not isinstance(dados, dict):
        raise ValueError("Dados inválidos para salvar O.S.")

    status_final = normalizar_status_orcamento(dados.get("status", "AGUARDANDO"))

    owns_connection = cursor is None
    if owns_connection:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                _executar_salvar_orcamento(
                    cursor, os_id, dados, sinal, saldo, pagamentos, valor_recebido, status_final,
                    operation_id=operation_id,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    else:
        _executar_salvar_orcamento(
            cursor, os_id, dados, sinal, saldo, pagamentos, valor_recebido, status_final,
            operation_id=operation_id,
        )


def _executar_salvar_orcamento(
    cursor, os_id: int, dados: dict[str, Any], sinal: float, saldo: float,
    pagamentos: list[tuple[str, float]] | None, valor_recebido: float, status_final: str,
    operation_id: str | None = None,
) -> None:
    """Corpo da persistência de O.S. executado sobre um cursor existente."""
    cursor.execute("SELECT status, sinal, saldo FROM orcamentos_aguardo WHERE id = ?", (int(os_id),))
    registro_existente = cursor.fetchone()
    sinal_existente = 0.0
    saldo_existente = 0.0
    if registro_existente:
        status_existente = str(registro_existente[0] or "").strip().upper()
        if status_existente == "EXCLUIDO":
            raise ValueError(f"A O.S. {int(os_id)} está arquivada e não pode ser alterada.")
        try:
            sinal_existente = float(registro_existente[1] or 0.0)
        except Exception:
            sinal_existente = 0.0
        try:
            saldo_existente = float(registro_existente[2] or 0.0)
        except Exception:
            saldo_existente = 0.0

    # Soma o novo sinal ao existente apenas quando há pagamentos (sinal manual acumulativo)
    # O sinal dos pagamentos e' somado ao sinal existente; o parametro 'sinal' e' ignorado
    # quando pagamentos is not None (ele representa o sinal ja registrado no banco).
    if pagamentos is not None:
        # Garante tabela de idempotência quando operation_id for informado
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

        # Apenas processa recebimentos quando há valor efetivamente recebido agora
        if valor_recebido > 0:
            # Valida que a soma dos pagamentos corresponde ao valor recebido
            try:
                soma_pagamentos = sum(float(v or 0) for _, v in pagamentos)
            except Exception:
                soma_pagamentos = 0.0
            if abs(soma_pagamentos - float(valor_recebido)) > 0.009:
                raise ValueError("A soma dos pagamentos nao corresponde ao valor recebido.")

            # Verifica idempotência por operation_id antes de qualquer gravação
            if operation_id:
                cursor.execute(
                    "SELECT 1 FROM operacoes_recebimento_os WHERE operation_id = ?",
                    (str(operation_id),),
                )
                if cursor.fetchone():
                    return  # Operacao ja registrada: nao duplica

            data_hoje = datetime.now().strftime("%d/%m/%Y")
            cliente_nome = str(dados.get("cliente", ""))
            prefixo = f"O.S. {int(os_id)} - {cliente_nome.strip()}"
            cursor.execute(
                "SELECT COUNT(*) FROM fluxo_caixa WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA' "
                "AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO') "
                "AND descricao LIKE ?",
                (f"SINAL O.S. {int(os_id)} - %",),
            )
            if int(cursor.fetchone()[0] or 0):
                prefixo = f"SINAL {prefixo}"

            # Filtra pagamentos nao duplicados (mesmo valor+metodo para esta OS)
            pagamentos_unicos = []
            valor_total_cents = 0
            for metodo, valor in pagamentos:
                metodo_norm = str(metodo or "").strip().upper()
                try:
                    valor_cents = int(round(float(valor) * 100))
                except Exception:
                    valor_cents = 0
                if valor_cents <= 0:
                    continue
                # Evita duplicacao: mesmo valor+metodo para esta OS ja existe?
                cursor.execute(
                    """
                    SELECT 1 FROM fluxo_caixa
                    WHERE descricao LIKE ?
                      AND valor = ?
                      AND metodo_pagamento = ?
                      AND UPPER(COALESCE(tipo, '')) = 'ENTRADA'
                    """,
                    (f"O.S. {int(os_id)} - %", valor_cents / 100, metodo_norm),
                )
                if cursor.fetchone():
                    continue
                pagamentos_unicos.append((metodo_norm, valor_cents))
                valor_total_cents += valor_cents

            sinal_final = sinal_existente + valor_total_cents / 100.0

            # Valida que o sinal acumulado não excede o total
            try:
                total_os = float(dados.get("total", 0.0) or 0.0)
            except Exception:
                total_os = 0.0
            if sinal_final > total_os:
                raise ValueError(f"Sinal (R$ {sinal_final:.2f}) nao pode exceder o total da O.S. (R$ {total_os:.2f}).")

            # Insere pagamentos no fluxo_caixa
            for metodo_norm, valor_cents in pagamentos_unicos:
                descricao = f"{prefixo} [APROVACAO] [{metodo_norm}]"
                cursor.execute(
                    """
                    INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
                    VALUES (?, ?, 'ENTRADA', ?, 'ORDEM DE SERVICO', ?)
                    """,
                    (data_hoje, descricao, valor_cents / 100, metodo_norm),
                )

            if operation_id:
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO operacoes_recebimento_os
                    (os_id, etapa, operation_id, valor_total_cents, data_registro)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (int(os_id), "APROVACAO", str(operation_id), valor_total_cents, data_hoje),
                )
        else:
            # Sem recebimento agora (ex. pagamento na entrega): sinal inalterado
            sinal_final = sinal_existente
    else:
        sinal_final = sinal_existente

    # Ajusta o saldo para refletir o sinal: saldo = total - sinal_final
    try:
        total_os = float(dados.get("total", 0.0) or 0.0)
    except Exception:
        total_os = 0.0
    saldo_final = total_os - sinal_final
    if saldo_final < 0:
        saldo_final = 0.0

    cursor.execute(
        """
        INSERT OR REPLACE INTO orcamentos_aguardo
        (id, cliente, telefone_cliente_whatsapp, equipamento, defeito, resumo_equipamento_defeito,
         valor_total, sinal, saldo, status, data, itens_detalhes, dados_adicionais)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(os_id),
            str(dados.get("cliente", "")),
            str(dados.get("telefone_cliente_whatsapp", "")),
            str(dados.get("equipamento", "")),
            str(dados.get("defeito", "")),
            str(dados.get("resumo_equipamento_defeito", "")),
            float(dados.get("total", 0.0) or 0.0),
            sinal_final,
            saldo_final,
            str(status_final),
            str(dados.get("data", "")),
            str(dados.get("itens_json", "[]")),
            str(dados.get("dados_adicionais", "{}")),
        ),
    )
    cursor.execute("INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('ultimo_orcamento', ?)", (int(os_id),))


def garantir_colunas_orcamentos_aguardo() -> None:
    """Garante estrutura mínima do banco usada pela tela de O.S."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS status_orcamento (
                    status TEXT PRIMARY KEY,
                    ativo INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            for status in ("ORÇAMENTO", "AGUARDANDO ORÇAMENTO", "EM ANDAMENTO", "APROVADO", "FINALIZADO", "REPROVADO", "ENTREGUE"):
                cursor.execute(
                    "INSERT OR REPLACE INTO status_orcamento (status, ativo) VALUES (?, 1)",
                    (status,),
                )
            cursor.execute("UPDATE orcamentos_aguardo SET status = ? WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO'", (STATUS_ORCAMENTO,))
            cursor.execute("UPDATE orcamentos_aguardo SET status = ? WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO ORCAMENTO'", (STATUS_AGUARDANDO_ORCAMENTO,))
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS esquemas_vistas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fabricante TEXT,
                    modelo TEXT,
                    url TEXT UNIQUE,
                    origem TEXT
                )
                """
            )
            cursor.execute("PRAGMA table_info(orcamentos_aguardo)")
            cols = {row[1] for row in cursor.fetchall()}
            if "telefone_cliente_whatsapp" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN telefone_cliente_whatsapp TEXT")
            if "resumo_equipamento_defeito" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN resumo_equipamento_defeito TEXT")
            if "status_entrega" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN status_entrega TEXT")
            if "data_finalizacao" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN data_finalizacao TEXT")
            if "data_entrega" not in cols:
                cursor.execute("ALTER TABLE orcamentos_aguardo ADD COLUMN data_entrega TEXT")
            garantir_estrutura_reforma_tributaria(cursor)
            cursor.execute(
                """
                UPDATE orcamentos_aguardo
                SET resumo_equipamento_defeito = TRIM(
                        COALESCE(NULLIF(equipamento, ''), '') ||
                        CASE
                            WHEN COALESCE(NULLIF(equipamento, ''), '') <> ''
                             AND COALESCE(NULLIF(defeito, ''), '') <> '' THEN ' - '
                            ELSE ''
                        END ||
                        COALESCE(NULLIF(defeito, ''), '')
                    )
                WHERE COALESCE(NULLIF(resumo_equipamento_defeito, ''), '') = ''
                """
            )
            cursor.execute(
                """
                UPDATE orcamentos_aguardo
                SET status_entrega = COALESCE(NULLIF(status_entrega, ''), 'PENDENTE'),
                    data_finalizacao = COALESCE(NULLIF(data_finalizacao, ''), 'Vazio'),
                    data_entrega = COALESCE(NULLIF(data_entrega, ''), 'Vazio')
                WHERE status_entrega IS NULL OR status_entrega = ''
                   OR data_finalizacao IS NULL OR data_finalizacao = ''
                   OR data_entrega IS NULL OR data_entrega = ''
                """
            )
            conn.commit()
    except Exception:
        logger.exception("Falha ao migrar a estrutura de orcamentos_aguardo.")
        raise


def registrar_historico_os(
    os_id: int,
    status_novo: str,
    acao: str,
    usuario: str | None = None,
    status_anterior: str | None = None,
    detalhes: str | None = None,
    dados_adicionais: str | None = None,
    manutencao_preventiva: str | None = None,
    documento_tipo: str | None = None,
    cursor=None,
    raise_on_error: bool = False,
    ciclo_id: int | None = None,
) -> int | None:
    """Registra um evento no histórico de O.S. (append-only).

    Retorna o id do registro inserido ou None em caso de falha (a menos que
    raise_on_error=True, que propaga a exceção).
    """
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _executar(cur) -> int:
        _garantir_tabela_historico_os(cur)
        colunas = _colunas_tabela(cur, "historico_os")
        campos = [
            "os_id", "status_novo", "acao", "usuario", "status_anterior",
            "detalhes", "data_hora",
        ]
        valores = [
            int(os_id), str(status_novo or ""), str(acao), str(usuario or ""),
            str(status_anterior or ""), str(detalhes or ""), agora,
        ]
        if "dados_adicionais" in colunas:
            campos.append("dados_adicionais")
            valores.append(str(dados_adicionais) if dados_adicionais is not None else None)
        if "manutencao_preventiva" in colunas:
            campos.append("manutencao_preventiva")
            valores.append(str(manutencao_preventiva) if manutencao_preventiva is not None else None)
        if "documento_tipo" in colunas:
            campos.append("documento_tipo")
            valores.append(str(documento_tipo) if documento_tipo is not None else None)
        if "ciclo_id" in colunas and ciclo_id is not None:
            campos.append("ciclo_id")
            valores.append(int(ciclo_id))
        if "dados_adicionais_copia" in colunas and "dados_adicionais" not in colunas:
            campos.append("dados_adicionais_copia")
            valores.append(str(dados_adicionais) if dados_adicionais is not None else None)
        if "manutencao_preventiva_copia" in colunas:
            campos.append("manutencao_preventiva_copia")
            valores.append(str(manutencao_preventiva) if manutencao_preventiva is not None else None)
        placeholders = ", ".join("?" for _ in campos)
        cur.execute(
            f"INSERT INTO historico_os ({', '.join(campos)}) VALUES ({placeholders})",
            valores,
        )
        return int(cur.lastrowid or 0)

    try:
        if cursor is not None:
            return _executar(cursor)
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                hid = _executar(cur)
                conn.commit()
                return hid
            except Exception:
                conn.rollback()
                if raise_on_error:
                    raise
                return None
    except Exception as exc:
        logger.exception("Falha ao registrar histórico de O.S. %s: %s", os_id, exc)
        if raise_on_error:
            raise
        return None


def obter_status_os(os_id: int) -> str | None:
    """Retorna o status atual de uma O.S. ou None se não existir."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT status FROM orcamentos_aguardo WHERE id = ?", (int(os_id),))
            row = cursor.fetchone()
            return str(row[0]) if row else None
    except Exception:
        logger.exception("Falha ao obter status da O.S. %s.", os_id)
        return None


def obter_historico_os(os_id: int) -> list[dict[str, Any]]:
    """Lista o histórico de eventos de uma O.S., ordenado por data/hora."""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            _garantir_tabela_historico_os(cursor)
            _col_hist = _colunas_tabela(cursor, "historico_os")
            _sel_ciclo = "ciclo_id" if "ciclo_id" in _col_hist else "NULL AS ciclo_id"
            cursor.execute(
                f"""
                SELECT id, os_id, status_anterior, status_novo, acao, usuario,
                       data_hora, detalhes, dados_adicionais, manutencao_preventiva,
                       documento_tipo, {_sel_ciclo}
                FROM historico_os
                WHERE os_id = ?
                ORDER BY data_hora ASC, id ASC
                """,
                (int(os_id),),
            )
            colunas = [d[0] for d in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception:
        logger.exception("Falha ao obter histórico da O.S. %s.", os_id)
        return []


def migrar_manutencao_preventiva_bases_antigas() -> dict[str, Any]:
    """Migra manutenção preventiva para bases antigas de O.S.

    Processa O.S. FINALIZADA, APROVADA e EM ANDAMENTO que precisam de
    configuração de manutenção preventiva. É idempotente: execuções
    repetidas não duplicam nem alteram indevidamente o cronograma.

    Retorna dicionário com chaves: processados, ignorados, erros, motivo.
    """
    resultado: dict[str, Any] = {"processados": 0, "ignorados": 0, "erros": 0, "motivo": "sucesso"}

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            try:
                # Verifica se já foi executado (idempotência)
                cursor.execute(
                    "SELECT valor FROM configuracoes WHERE chave = 'mp_migration_v1'"
                )
                flag_row = cursor.fetchone()
                if flag_row and str(flag_row[0] or "") == "1":
                    conn.rollback()
                    resultado["motivo"] = "ja_executado"
                    return resultado

                _garantir_tabela_historico_os(cursor)

                # Garante a coluna em bases antigas antes do SELECT.
                for _tabela in ("orcamentos_aguardo", "historico_os"):
                    cursor.execute(f"PRAGMA table_info({_tabela})")
                    _colunas = {str(row[1]).lower() for row in cursor.fetchall()}
                    if _colunas and "manutencao_preventiva" not in _colunas:
                        cursor.execute(
                            f"ALTER TABLE {_tabela} "
                            "ADD COLUMN manutencao_preventiva TEXT"
                        )

                # Busca O.S. candidatas: FINALIZADA, APROVADA, EM ANDAMENTO
                cursor.execute(
                    """
                    SELECT id, status, data_finalizacao, manutencao_preventiva
                    FROM orcamentos_aguardo
                    WHERE UPPER(COALESCE(status,'')) IN ('FINALIZADO', 'APROVADO', 'EM ANDAMENTO')
                    """
                )
                rows = cursor.fetchall()

                agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                for os_id, status, data_finalizacao, mp_json in rows:
                    os_id_int = int(os_id)
                    status_upper = str(status or "").strip().upper()
                    mp = {}
                    try:
                        mp = json.loads(str(mp_json or "{}") or "{}")
                    except Exception:
                        mp = {}

                    manutencao = mp.get("manutencao", {}) if isinstance(mp, dict) else {}
                    aprovacao = mp.get("aprovacao", {}) if isinstance(mp, dict) else {}

                    if status_upper == "FINALIZADO":
                        # FINALIZADA: pular silenciosamente se data_finalizacao inválida/vazia
                        if not data_finalizacao or str(data_finalizacao).strip().lower() in ("", "vazio"):
                            continue

                        # Valida se a data é parseável
                        data_valida = False
                        try:
                            from datetime import datetime as _dt
                            _dt.strptime(str(data_finalizacao), "%d/%m/%Y")
                            data_valida = True
                        except Exception:
                            data_valida = False
                        if not data_valida:
                            continue

                        # FINALIZADA: sempre processar se precisar de MP
                        tipo_intervalo = str(manutencao.get("tipo_intervalo", "")).strip().lower()
                        proxima_revisao = str(manutencao.get("proxima_revisao", "")).strip()

                        if tipo_intervalo and proxima_revisao:
                            # Já tem MP completa - ignorar
                            resultado["ignorados"] += 1
                            continue

                        # Define tipo_intervalo padrão se não tiver
                        if not tipo_intervalo:
                            tipo_intervalo = "6_meses"
                            manutencao["tipo_intervalo"] = tipo_intervalo

                        # Calcula data_hora_finalizacao se não tiver
                        data_hora_finalizacao = str(manutencao.get("data_hora_finalizacao", "")).strip()
                        if not data_hora_finalizacao and data_finalizacao and data_finalizacao not in ("", "Vazio"):
                            try:
                                from datetime import datetime as _dt
                                dt = _dt.strptime(data_finalizacao, "%d/%m/%Y")
                                data_hora_finalizacao = dt.strftime("%Y-%m-%d %H:%M:%S")
                            except Exception:
                                data_hora_finalizacao = ""
                        manutencao["data_hora_finalizacao"] = data_hora_finalizacao or ""

                        # Calcula proxima_revisao se não tiver
                        if not proxima_revisao and data_finalizacao and data_finalizacao not in ("", "Vazio"):
                            try:
                                from core.os_service import calcular_proxima_revisao_mp
                                meses = manutencao.get("meses")
                                proxima_revisao_calc = calcular_proxima_revisao_mp(
                                    tipo_intervalo, meses, data_finalizacao
                                )
                                if proxima_revisao_calc:
                                    proxima_revisao = proxima_revisao_calc
                                    manutencao["proxima_revisao"] = proxima_revisao
                            except Exception:
                                pass

                        mp["manutencao"] = manutencao
                        novo_mp_json = json.dumps(mp, ensure_ascii=False)

                        cursor.execute(
                            "UPDATE orcamentos_aguardo SET manutencao_preventiva = ? WHERE id = ?",
                            (novo_mp_json, os_id_int),
                        )

                        detalhes = f"Migração automática: tipo_intervalo={tipo_intervalo}, proxima_revisao={proxima_revisao or 'n/a'}"
                        registrar_historico_os(
                            os_id_int,
                            status_upper,
                            "MP_MIGRACAO",
                            usuario="sistema",
                            status_anterior=status_upper,
                            detalhes=detalhes,
                            manutencao_preventiva=novo_mp_json,
                            cursor=cursor,
                            raise_on_error=True,
                        )
                        resultado["processados"] += 1

                    elif status_upper in ("APROVADO", "EM ANDAMENTO"):
                        # Só processa se tiver aprovação registrada no JSON
                        if not aprovacao or not isinstance(aprovacao, dict) or not aprovacao.get("data_hora"):
                            resultado["ignorados"] += 1
                            continue

                        tipo_intervalo = str(manutencao.get("tipo_intervalo", "")).strip().lower()
                        proxima_revisao = str(manutencao.get("proxima_revisao", "")).strip()

                        if tipo_intervalo:
                            # Já tem intervalo definido - ignorar
                            resultado["ignorados"] += 1
                            continue

                        # Define tipo_intervalo padrão 6_meses, NÃO define proxima_revisao
                        manutencao["tipo_intervalo"] = "6_meses"
                        mp["manutencao"] = manutencao
                        novo_mp_json = json.dumps(mp, ensure_ascii=False)

                        cursor.execute(
                            "UPDATE orcamentos_aguardo SET manutencao_preventiva = ? WHERE id = ?",
                            (novo_mp_json, os_id_int),
                        )

                        detalhes = "intervalo padrão aplicado: 6 meses"
                        registrar_historico_os(
                            os_id_int,
                            status_upper,
                            "MP_MIGRACAO",
                            usuario="sistema",
                            status_anterior=status_upper,
                            detalhes=detalhes,
                            manutencao_preventiva=novo_mp_json,
                            cursor=cursor,
                            raise_on_error=True,
                        )
                        resultado["processados"] += 1

                    else:
                        # ABERTA, REPROVADA, etc. - ignorar
                        resultado["ignorados"] += 1

                # Marca como executado
                cursor.execute(
                    "INSERT OR REPLACE INTO configuracoes (chave, valor) VALUES ('mp_migration_v1', '1')"
                )
                conn.commit()
                return resultado

            except Exception:
                logger.exception("Falha na migração de manutenção preventiva; rollback executado.")
                conn.rollback()
                resultado["processados"] = 0
                resultado["erros"] += 1
                resultado["motivo"] = "falha_com_rollback"
                return resultado
    except Exception as exc:
        logger.exception("Falha na migração de manutenção preventiva: %s", exc)
        resultado["erros"] += 1
        resultado["motivo"] = "falha_com_rollback"
        return resultado
