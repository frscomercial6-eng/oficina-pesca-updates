# -*- coding: utf-8 -*-
"""Migração idempotente do módulo FRS Logística (SQLite local).

Cria as tabelas:
- ``envios``                  : envios logísticos (vinculados ou não a uma O.S.)
- ``envios_eventos``          : eventos de rastreio (idempotentes por provider+event_id)
- ``config_logistica``        : configurações NÃO secretas (chave/valor)
- ``operacoes_logisticas``    : operações persistentes de contratação/rastreio,
                                com correlação por ``operation_id``, origem,
                                provedor, estado, payload e hash de integridade.

Não altera tabelas existentes (PDV, financeiro, O.S., licenciamento).
"""

from __future__ import annotations

import json
import uuid

import config
from config import get_logger

logger = get_logger()


def _registrar_alerta(cur, chave: str, severidade: str, detalhe: dict) -> None:
    cur.execute(
        """
        INSERT INTO logistica_alertas_integridade
            (chave, severidade, detalhe_json, criado_em, atualizado_em)
        VALUES (?, ?, ?, datetime('now'), datetime('now'))
        ON CONFLICT(chave) DO UPDATE SET
            severidade=excluded.severidade,
            detalhe_json=excluded.detalhe_json,
            atualizado_em=datetime('now')
        """,
        (chave, severidade, json.dumps(detalhe, ensure_ascii=False)),
    )


def _float_legado(valor, campo: str, os_id: int, cur):
    try:
        return float(valor or 0), True
    except (TypeError, ValueError):
        _registrar_alerta(
            cur,
            f"backfill-os-{os_id}-{campo}",
            "ALTA",
            {
                "os_id": os_id,
                "campo": campo,
                "valor_original": valor,
                "mensagem": "Valor legado inválido preservado sem conversão.",
            },
        )
        return 0.0, False


def _id_inteiro_legado(valor, campo: str, os_id: int, cur) -> int | None:
    if valor in (None, ""):
        return None
    try:
        return int(valor)
    except (TypeError, ValueError):
        _registrar_alerta(
            cur,
            f"backfill-os-{os_id}-{campo}",
            "ALTA",
            {
                "os_id": os_id,
                "campo": campo,
                "valor_original": valor,
                "mensagem": "Identificador legado inválido preservado.",
            },
        )
        return None


def _garantir_indices_externos(cur) -> None:
    cur.execute(
        """
        SELECT LOWER(TRIM(provider)) AS provider_norm,
               provider_shipment_id,
               COUNT(*) AS qtd
        FROM envios
        WHERE TRIM(COALESCE(provider, '')) <> ''
          AND TRIM(COALESCE(provider_shipment_id, '')) <> ''
        GROUP BY LOWER(TRIM(provider)), provider_shipment_id
        HAVING COUNT(*) > 1
        """
    )
    duplicados_envios = cur.fetchall()
    if duplicados_envios:
        _registrar_alerta(
            cur,
            "duplicidade-envio-externo",
            "CRITICA",
            {
                "mensagem": "Índice único de envio externo não foi criado.",
                "quantidade_grupos": len(duplicados_envios),
                "grupos": [
                    {"provider": row[0], "provider_shipment_id": row[1], "qtd": row[2]}
                    for row in duplicados_envios[:50]
                ],
            },
        )
    else:
        cur.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_envios_provider_shipment_norm
            ON envios(LOWER(TRIM(provider)), provider_shipment_id)
            WHERE TRIM(COALESCE(provider, '')) <> ''
              AND TRIM(COALESCE(provider_shipment_id, '')) <> ''
            """
        )

    cur.execute(
        """
        SELECT LOWER(TRIM(provider)) AS provider_norm,
               provider_operation_id,
               COUNT(*) AS qtd
        FROM operacoes_logisticas
        WHERE TRIM(COALESCE(provider, '')) <> ''
          AND TRIM(COALESCE(provider_operation_id, '')) <> ''
        GROUP BY LOWER(TRIM(provider)), provider_operation_id
        HAVING COUNT(*) > 1
        """
    )
    duplicadas_operacoes = cur.fetchall()
    if duplicadas_operacoes:
        _registrar_alerta(
            cur,
            "duplicidade-operacao-externa",
            "CRITICA",
            {
                "mensagem": "Índice único de operação externa não foi criado.",
                "quantidade_grupos": len(duplicadas_operacoes),
                "grupos": [
                    {
                        "provider": row[0],
                        "provider_operation_id": row[1],
                        "qtd": row[2],
                    }
                    for row in duplicadas_operacoes[:50]
                ],
            },
        )
    else:
        cur.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_operacoes_provider_operation_norm
            ON operacoes_logisticas(LOWER(TRIM(provider)), provider_operation_id)
            WHERE TRIM(COALESCE(provider, '')) <> ''
              AND TRIM(COALESCE(provider_operation_id, '')) <> ''
            """
        )


def _backfill_identificadores_equipamento(cur) -> None:
    """Adiciona IDs imutáveis aos equipamentos sem alterar outros campos."""
    cur.execute("PRAGMA table_info(orcamentos_aguardo)")
    colunas = {str(row[1]).lower() for row in cur.fetchall()}
    if not {"id", "dados_adicionais"}.issubset(colunas):
        return
    campos_legado = [
        "equipamento",
        "defeito",
        "itens_detalhes",
    ]
    selecionar = ["id", "dados_adicionais"] + [
        campo for campo in campos_legado if campo in colunas
    ]
    cur.execute(
        f"SELECT {', '.join(selecionar)} FROM orcamentos_aguardo"
    )
    colunas_linha = [item[0] for item in cur.description]
    for linha in cur.fetchall():
        registro = dict(zip(colunas_linha, linha))
        os_id = registro["id"]
        dados_brutos = registro.get("dados_adicionais")
        if not dados_brutos:
            dados = {}
        else:
            try:
                dados = json.loads(str(dados_brutos))
            except (TypeError, ValueError):
                _registrar_alerta(
                    cur,
                    f"backfill-os-{os_id}-dados-adicionais",
                    "ALTA",
                    {
                        "os_id": os_id,
                        "campo": "dados_adicionais",
                        "mensagem": "JSON legado inválido preservado sem alteração.",
                    },
                )
                continue
            if not isinstance(dados, dict):
                continue
        equipamentos = dados.get("equipamentos")
        if not isinstance(equipamentos, list):
            try:
                itens = json.loads(str(registro.get("itens_detalhes") or "[]"))
            except (TypeError, ValueError):
                itens = []
            if not (
                registro.get("equipamento")
                or registro.get("defeito")
                or isinstance(itens, list) and itens
            ):
                continue
            opcional_valor, opcional_ok = _float_legado(
                dados.get("opcional"), "opcional", os_id, cur
            )
            frete_valor, frete_ok = _float_legado(
                dados.get("frete"), "frete", os_id, cur
            )
            desconto_valor, desconto_ok = _float_legado(
                dados.get("desconto"), "desconto", os_id, cur
            )
            if not (opcional_ok and frete_ok and desconto_ok):
                continue
            equipamentos = [
                {
                    "equipamento": str(registro.get("equipamento") or ""),
                    "defeito": str(registro.get("defeito") or ""),
                    "itens": itens if isinstance(itens, list) else [],
                    "opcional": opcional_valor,
                    "frete": frete_valor,
                    "desconto": desconto_valor,
                    "prazo": str(dados.get("prazo") or "7 dias úteis"),
                    "obs": str(dados.get("obs") or ""),
                }
            ]
            dados["equipamentos"] = equipamentos
            alterado_estrutura = True
        else:
            alterado_estrutura = False
        alterado = alterado_estrutura
        ids_existentes: set[str] = set()
        for indice, equipamento in enumerate(equipamentos):
            if not isinstance(equipamento, dict):
                continue
            equipamento_id = str(equipamento.get("equipamento_id") or "").strip()
            if not equipamento_id or equipamento_id in ids_existentes:
                equipamento_id = uuid.uuid4().hex
                equipamento["equipamento_id"] = equipamento_id
                alterado = True
            ids_existentes.add(equipamento_id)
            if "frete" in equipamento:
                _float_legado(equipamento.get("frete"), "frete", os_id, cur)
            referencia = str(equipamento.get("logistica_equipamento_ref") or "")
            if referencia and not equipamento.get("logistica_equipamento_id"):
                equipamento["logistica_equipamento_id"] = equipamento_id
                alterado = True
            if equipamento.get("logistica_envio_id") and not equipamento.get(
                "logistica_equipamento_id"
            ):
                equipamento["logistica_equipamento_id"] = equipamento_id
                alterado = True
            if not equipamento.get("ref") and alterado:
                equipamento["ref_legado_migrado"] = f"equip-{indice}"
            if equipamento_id:
                envio_id = equipamento.get("logistica_envio_id")
                operation_id_bruto = equipamento.get("logistica_operation_id")
                operation_id = str(operation_id_bruto or "")
                if (
                    operation_id_bruto not in (None, "")
                    and not isinstance(operation_id_bruto, str)
                ):
                    _registrar_alerta(
                        cur,
                        f"backfill-os-{os_id}-logistica-operation-id",
                        "ALTA",
                        {
                            "os_id": os_id,
                            "campo": "logistica_operation_id",
                            "valor_original": operation_id_bruto,
                            "mensagem": (
                                "Identificador de operação legado inválido "
                                "preservado."
                            ),
                        },
                    )
                envio_id_normalizado = _id_inteiro_legado(
                    envio_id, "logistica_envio_id", os_id, cur
                )
                if envio_id_normalizado is not None:
                    frete_migrado, frete_ok = _float_legado(
                        equipamento.get("frete"), "frete", os_id, cur
                    )
                    if not frete_ok:
                        continue
                    cur.execute(
                        """
                        UPDATE envios
                        SET equipamento_id = ?,
                            operation_id = CASE
                                WHEN COALESCE(operation_id, '') = '' THEN ?
                                ELSE operation_id
                            END,
                            valor_repassado_cliente = CASE
                                WHEN COALESCE(valor_repassado_cliente, 0) = 0
                                THEN ?
                                ELSE valor_repassado_cliente
                            END
                        WHERE id = ? AND os_id = ?
                        """,
                        (
                            equipamento_id,
                            operation_id,
                            frete_migrado,
                            envio_id_normalizado,
                            int(os_id),
                        ),
                    )
                if operation_id and isinstance(operation_id, str):
                    cur.execute(
                        """
                        UPDATE operacoes_logisticas
                        SET equipamento_id = ?
                        WHERE operation_id = ?
                          AND source_type = 'OS'
                          AND source_id = ?
                        """,
                        (equipamento_id, operation_id, int(os_id)),
                    )
        if alterado:
            cur.execute(
                "UPDATE orcamentos_aguardo SET dados_adicionais = ? WHERE id = ?",
                (json.dumps(dados, ensure_ascii=False), os_id),
            )


def garantir_estrutura_rastreio_inicial() -> bool:
    """Garante o schema de rastreio uma única vez por instalação.

    Bases antigas podem nascer sem ``envios``/``envios_eventos``. A criação é
    aditiva, não apaga dados e fica registrada por flag para não repetir custo
    em cada login. Não insere registros de rastreio artificiais.
    """
    try:
        with config.get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='envios'"
            )
            tem_envios = cursor.fetchone() is not None
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='envios_eventos'"
            )
            tem_eventos = cursor.fetchone() is not None
            cursor.execute(
                "SELECT valor FROM configuracoes WHERE chave = 'logistica_estrutura_v1'"
            )
            flag = cursor.fetchone()
            if tem_envios and tem_eventos and flag and str(flag[0]) == "1":
                return True

        garantir_estrutura_logistica()
        with config.get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR REPLACE INTO configuracoes "
                "(chave, valor) VALUES ('logistica_estrutura_v1', '1')"
            )
            conn.commit()
        logger.info("Estrutura de rastreio garantida com sucesso.")
        return True
    except Exception:
        logger.exception("Falha ao garantir estrutura de rastreio; seguindo sem bloqueio.")
        return False


def garantir_estrutura_logistica() -> None:
    """Cria as tabelas de logística se não existirem. Idempotente."""
    try:
        with config.get_db_connection() as conn:
            cur = conn.cursor()

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS envios (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    os_id INTEGER,
                    provider TEXT NOT NULL DEFAULT '',
                    provider_shipment_id TEXT,
                    transportadora TEXT,
                    servico TEXT,
                    codigo_rastreio TEXT,
                    tracking_url TEXT,
                    valor_frete REAL DEFAULT 0,
                    peso REAL DEFAULT 0,
                    dims_json TEXT,
                    status_envio TEXT,
                    data_envio TEXT,
                    previsao_entrega TEXT,
                    payload_json TEXT,
                    criado_em TEXT,
                    atualizado_em TEXT
                )
                """
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS logistica_alertas_integridade (
                    chave TEXT PRIMARY KEY,
                    severidade TEXT NOT NULL DEFAULT '',
                    detalhe_json TEXT NOT NULL DEFAULT '{}',
                    criado_em TEXT,
                    atualizado_em TEXT
                )
                """
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS envios_eventos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL DEFAULT '',
                    event_id TEXT NOT NULL DEFAULT '',
                    status TEXT,
                    payload_json TEXT,
                    recebido_em TEXT,
                    processado INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (provider, event_id)
                )
                """
            )
            cur.execute("PRAGMA table_info(envios_eventos)")
            colunas_eventos = {str(row[1]).lower() for row in cur.fetchall()}
            if "event_id" not in colunas_eventos or "provider" not in colunas_eventos:
                raise RuntimeError(
                    "Tabela envios_eventos legada sem provider/event_id; "
                    "migração interrompida sem apagar eventos."
                )
            novas_colunas_eventos = (
                ("status", "TEXT"),
                ("payload_json", "TEXT"),
                ("recebido_em", "TEXT"),
                ("processado", "INTEGER NOT NULL DEFAULT 0"),
                ("envio_id", "INTEGER"),
            )
            for nome, tipo in novas_colunas_eventos:
                if nome not in colunas_eventos:
                    cur.execute(f"ALTER TABLE envios_eventos ADD COLUMN {nome} {tipo}")

            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_envios_eventos_envio "
                "ON envios_eventos(envio_id)"
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS config_logistica (
                    chave TEXT PRIMARY KEY,
                    valor TEXT
                )
                """
            )

            cur.execute("PRAGMA table_info(envios)")
            colunas_envios = {str(row[1]).lower() for row in cur.fetchall()}
            novas_colunas = (
                ("os_id", "INTEGER"),
                ("provider", "TEXT NOT NULL DEFAULT ''"),
                ("provider_shipment_id", "TEXT"),
                ("transportadora", "TEXT"),
                ("servico", "TEXT"),
                ("codigo_rastreio", "TEXT"),
                ("tracking_url", "TEXT"),
                ("valor_frete", "REAL DEFAULT 0"),
                ("peso", "REAL DEFAULT 0"),
                ("dims_json", "TEXT"),
                ("status_envio", "TEXT"),
                ("data_envio", "TEXT"),
                ("previsao_entrega", "TEXT"),
                ("payload_json", "TEXT"),
                ("criado_em", "TEXT"),
                ("atualizado_em", "TEXT"),
                ("source_type", "TEXT"),
                ("source_id", "INTEGER"),
                ("valor_cotado", "REAL DEFAULT 0"),
                ("valor_cobrado_cliente", "REAL DEFAULT 0"),
                ("custo_real_transportadora", "REAL DEFAULT 0"),
                ("resultado_frete", "REAL DEFAULT 0"),
                ("quote_id", "TEXT"),
                ("label_url", "TEXT"),
                ("modalidade_entrega", "TEXT"),
                ("destinatario_json", "TEXT"),
                ("contratado_em", "TEXT"),
                ("cancelado_em", "TEXT"),
            )
            for nome, tipo in novas_colunas:
                if nome not in colunas_envios:
                    cur.execute(f"ALTER TABLE envios ADD COLUMN {nome} {tipo}")
            novas_colunas_envio = (
                ("equipamento_id", "TEXT"),
                ("operation_id", "TEXT"),
                ("draft_operation_id", "TEXT"),
                ("draft_context_hash", "TEXT"),
                ("valor_repassado_cliente", "REAL DEFAULT 0"),
                ("custo_estimado", "REAL DEFAULT 0"),
                ("custo_confirmado_estado", "TEXT"),
                ("custo_confirmado_origem", "TEXT"),
            )
            colunas_envios = {
                *colunas_envios,
                *(nome for nome, _ in novas_colunas),
            }
            for nome, tipo in novas_colunas_envio:
                if nome not in colunas_envios:
                    cur.execute(f"ALTER TABLE envios ADD COLUMN {nome} {tipo}")

            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_envios_os_id ON envios(os_id)"
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS operacoes_logisticas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    operation_id TEXT NOT NULL UNIQUE,
                    source_type TEXT NOT NULL DEFAULT '',
                    source_id INTEGER,
                    provider TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'RASCUNHO',
                    payload_json TEXT,
                    payload_hash TEXT,
                    provider_operation_id TEXT,
                    contratado_em TEXT,
                    atualizado_em TEXT,
                    criado_em TEXT
                )
                """
            )

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pdv_rascunho_claims (
                    draft_operation_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    owner_token TEXT NOT NULL,
                    fencing_version INTEGER NOT NULL,
                    expira_em INTEGER NOT NULL,
                    criado_em TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_pdv_rascunho_claims_expira "
                "ON pdv_rascunho_claims(expira_em)"
            )

            cur.execute("PRAGMA table_info(operacoes_logisticas)")
            colunas_operacoes = {str(row[1]).lower() for row in cur.fetchall()}
            if "operation_id" not in colunas_operacoes:
                raise RuntimeError(
                    "Tabela operacoes_logisticas legada sem operation_id; "
                    "migração interrompida sem alterar vínculos."
                )
            novas_colunas_operacoes = (
                ("source_type", "TEXT NOT NULL DEFAULT ''"),
                ("source_id", "INTEGER"),
                ("provider", "TEXT NOT NULL DEFAULT ''"),
                ("state", "TEXT NOT NULL DEFAULT 'RASCUNHO'"),
                ("payload_json", "TEXT"),
                ("payload_hash", "TEXT"),
                ("provider_operation_id", "TEXT"),
                ("contratado_em", "TEXT"),
                ("atualizado_em", "TEXT"),
                ("criado_em", "TEXT"),
                ("equipamento_id", "TEXT"),
                ("draft_operation_id", "TEXT"),
                ("draft_context_hash", "TEXT"),
            )
            for nome, tipo in novas_colunas_operacoes:
                if nome not in colunas_operacoes:
                    cur.execute(
                        f"ALTER TABLE operacoes_logisticas ADD COLUMN {nome} {tipo}"
                    )

            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_operacoes_logisticas_origem "
                "ON operacoes_logisticas(source_type, source_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_operacoes_logisticas_state "
                "ON operacoes_logisticas(state)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_operacoes_logisticas_provider_op "
                "ON operacoes_logisticas(provider, provider_operation_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_operacoes_logisticas_draft "
                "ON operacoes_logisticas(source_type, draft_operation_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_envios_draft "
                "ON envios(source_type, draft_operation_id)"
            )

            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_envios_origem "
                "ON envios(source_type, source_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_envios_status ON envios(status_envio)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_envios_eventos_processado "
                "ON envios_eventos(processado)"
            )
            cur.execute(
                """
                SELECT LOWER(TRIM(provider)), event_id, COUNT(*) AS qtd
                FROM envios_eventos
                WHERE TRIM(COALESCE(provider, '')) <> ''
                  AND TRIM(COALESCE(event_id, '')) <> ''
                GROUP BY LOWER(TRIM(provider)), event_id
                HAVING COUNT(*) > 1
                """
            )
            eventos_duplicados = cur.fetchall()
            if eventos_duplicados:
                _registrar_alerta(
                    cur,
                    "duplicidade-evento-provider-normalizado",
                    "ALTA",
                    {
                        "mensagem": (
                            "Índice único normalizado de eventos não foi criado."
                        ),
                        "quantidade_grupos": len(eventos_duplicados),
                        "grupos": [
                            {
                                "provider": row[0],
                                "event_id": row[1],
                                "qtd": row[2],
                            }
                            for row in eventos_duplicados[:50]
                        ],
                    },
                )
            else:
                cur.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS ux_eventos_provider_event_norm
                    ON envios_eventos(LOWER(TRIM(provider)), event_id)
                    """
                )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_envios_equipamento "
                "ON envios(equipamento_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_operacoes_equipamento "
                "ON operacoes_logisticas(equipamento_id)"
            )
            _garantir_indices_externos(cur)
            cur.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type='table' AND name='orcamentos_aguardo'
                """
            )
            if cur.fetchone():
                _backfill_identificadores_equipamento(cur)

            conn.commit()
    except Exception as e:
        logger.exception("Falha ao garantir estrutura de logística: %s", e)
        raise