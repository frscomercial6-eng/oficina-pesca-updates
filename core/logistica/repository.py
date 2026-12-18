# -*- coding: utf-8 -*-
"""Persistência local do módulo FRS Logística (SQLite via config.get_db_connection).

Escopo desta etapa: envios, eventos de envio e configurações NÃO secretas.
Não armazena tokens/senhas; não executa chamadas a provedores.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from typing import Any

import config
from config import get_logger
from core.logistica.service import (
    OPERACAO_RASCUNHO,
    OPERACAO_VINCULADO,
    transicao_operacao_permitida,
    validar_operacao,
)

logger = get_logger()


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalizar_provider_provider(valor: Any) -> str:
    """Normaliza identificadores canônicos de provedor."""
    return str(valor or "").strip().lower()


# ---------------------------------------------------------------------------
#  Envios
# ---------------------------------------------------------------------------

_CAMPOS_ENVIO = [
    "os_id",
    "source_type",
    "source_id",
    "provider",
    "provider_shipment_id",
    "transportadora",
    "servico",
    "codigo_rastreio",
    "tracking_url",
    "valor_frete",
    "valor_cotado",
    "valor_cobrado_cliente",
    "custo_real_transportadora",
    "resultado_frete",
    "peso",
    "dims_json",
    "status_envio",
    "data_envio",
    "previsao_entrega",
    "quote_id",
    "label_url",
    "modalidade_entrega",
    "destinatario_json",
    "contratado_em",
    "cancelado_em",
    "payload_json",
    "equipamento_id",
    "operation_id",
    "draft_operation_id",
    "draft_context_hash",
    "valor_repassado_cliente",
    "custo_estimado",
    "custo_confirmado_estado",
    "custo_confirmado_origem",
]


_CAMPOS_INTEIROS = {"os_id", "source_id"}
_CAMPOS_FLOAT = {
    "valor_frete",
    "valor_cotado",
    "valor_cobrado_cliente",
    "custo_real_transportadora",
    "resultado_frete",
    "peso",
    "valor_repassado_cliente",
    "custo_estimado",
}


def _converter_valor(campo: str, valor: Any) -> Any:
    if campo in _CAMPOS_INTEIROS:
        return int(valor) if valor not in (None, "") else None
    if campo in _CAMPOS_FLOAT:
        try:
            return float(valor or 0)
        except (TypeError, ValueError):
            return 0.0
    if campo == "provider":
        return normalizar_provider_provider(valor)
    return "" if valor is None else str(valor)


_CAMPOS_OPERACAO = [
    "operation_id",
    "source_type",
    "source_id",
    "provider",
    "state",
    "payload_json",
    "payload_hash",
    "provider_operation_id",
    "contratado_em",
    "atualizado_em",
    "equipamento_id",
    "draft_operation_id",
    "draft_context_hash",
]

_CAMPOS_OPERACAO_ATUALIZAVEIS = {
    "source_type",
    "source_id",
    "provider",
    "payload_json",
    "payload_hash",
    "provider_operation_id",
    "contratado_em",
    "equipamento_id",
}

_SOURCE_TYPE_PDV = "PDV"
_SOURCE_TYPE_OS = "OS"
_SOURCE_TYPES_VINCULAVEIS = frozenset({_SOURCE_TYPE_PDV, _SOURCE_TYPE_OS})


def _converter_operacao_valor(campo: str, valor: Any) -> Any:
    if campo == "source_id":
        return int(valor) if valor not in (None, "") else None
    return "" if valor is None else str(valor)


def _converter_source_id_positivo(valor: Any) -> int:
    if valor in (None, "") or isinstance(valor, bool):
        raise ValueError("source_id deve ser um inteiro positivo.")
    if isinstance(valor, int):
        resultado = valor
    elif isinstance(valor, str):
        texto = valor.strip()
        if not texto:
            raise ValueError("source_id deve ser um inteiro positivo.")
        try:
            resultado = int(texto)
        except (TypeError, ValueError):
            raise ValueError("source_id deve ser um inteiro positivo.")
    else:
        raise ValueError("source_id deve ser um inteiro positivo.")
    if resultado <= 0:
        raise ValueError("source_id deve ser um inteiro positivo.")
    return resultado


def _payload_operacao(payload: Any) -> tuple[str, str]:
    if payload is None:
        texto = ""
    elif isinstance(payload, str):
        texto = payload
    else:
        texto = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(texto.encode("utf-8")).hexdigest()
    return texto, digest


def _validar_payload_hash_manual(payload_hash: Any, calculado: str) -> None:
    if payload_hash in (None, ""):
        return
    if str(payload_hash) != calculado:
        raise ValueError("payload_hash divergente do payload_json persistido.")


def _operacao_vinculada(atual: dict[str, Any]) -> bool:
    return str(atual.get("state") or "").strip().upper() == OPERACAO_VINCULADO


def _origem_operacao(atual: dict[str, Any]) -> tuple[str, int | None]:
    source_type = str(atual.get("source_type") or "").strip().upper()
    source_id = atual.get("source_id")
    if source_id in (None, ""):
        return source_type, None
    return source_type, int(source_id)


def _validar_alteracao_origem_pos_vinculo(
    atual: dict[str, Any], campos: dict[str, Any]
) -> None:
    if not _operacao_vinculada(atual):
        return
    source_type_atual, source_id_atual = _origem_operacao(atual)
    if "source_type" in campos:
        novo_tipo = str(campos.get("source_type") or "").strip().upper()
        if novo_tipo != source_type_atual:
            raise ValueError("Operação vinculada não permite alterar source_type.")
    if "source_id" in campos:
        novo_id = campos.get("source_id")
        novo_id = None if novo_id in (None, "") else int(novo_id)
        if novo_id != source_id_atual:
            raise ValueError("Operação vinculada não permite alterar source_id.")


def _linha_para_dict(cur, row) -> dict[str, Any] | None:
    if not row:
        return None
    colunas = [desc[0] for desc in cur.description]
    return dict(zip(colunas, row))


def _criar_operacao(conn, dados: dict[str, Any]) -> int:
    payload_json, payload_hash = _payload_operacao(dados.get("payload_json"))
    _validar_payload_hash_manual(dados.get("payload_hash"), payload_hash)
    agora = _agora()
    valores = {
        "operation_id": str(dados.get("operation_id") or uuid.uuid4()),
        "source_type": str(dados.get("source_type") or "").strip().upper(),
        "source_id": _converter_operacao_valor("source_id", dados.get("source_id")),
        "provider": normalizar_provider_provider(dados.get("provider")),
        "state": str(dados.get("state") or OPERACAO_RASCUNHO).strip().upper(),
        "payload_json": payload_json,
        "payload_hash": payload_hash,
        "provider_operation_id": str(dados.get("provider_operation_id") or ""),
        "contratado_em": str(dados.get("contratado_em") or ""),
        "atualizado_em": agora,
        "equipamento_id": str(dados.get("equipamento_id") or ""),
        "draft_operation_id": str(dados.get("draft_operation_id") or ""),
        "draft_context_hash": str(dados.get("draft_context_hash") or ""),
    }
    ok, msg = validar_operacao(valores["state"])
    if not ok:
        raise ValueError(msg)
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(operacoes_logisticas)")
    colunas_tabela = {str(row[1]).lower() for row in cur.fetchall()}
    campos_existentes = [
        campo for campo in _CAMPOS_OPERACAO if campo.lower() in colunas_tabela
    ]
    if "criado_em" in colunas_tabela:
        campos_existentes.append("criado_em")
    placeholders = ", ".join(["?"] * len(campos_existentes))
    valores_existentes = [
        agora if campo == "criado_em" else valores[campo]
        for campo in campos_existentes
    ]
    cur.execute(
        f"INSERT INTO operacoes_logisticas "
        f"({', '.join(campos_existentes)}) "
        f"VALUES ({placeholders})",
        valores_existentes,
    )
    return int(cur.lastrowid)


def criar_operacao_logistica(
    dados: dict[str, Any], conn: Any | None = None
) -> int:
    """Cria uma operação logística e retorna o id local."""
    if conn is None:
        with config.get_db_connection() as conexao:
            resultado = _criar_operacao(conexao, dados)
            conexao.commit()
            return resultado
    return _criar_operacao(conn, dados)


def obter_operacao_logistica(
    operation_id: str, conn: Any | None = None
) -> dict[str, Any] | None:
    """Retorna uma operação logística pelo operation_id."""
    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(
                "SELECT * FROM operacoes_logisticas WHERE operation_id = ?",
                (str(operation_id),),
            )
            return _linha_para_dict(cur, cur.fetchone())
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM operacoes_logisticas WHERE operation_id = ?",
        (str(operation_id),),
    )
    return _linha_para_dict(cur, cur.fetchone())


def listar_operacoes_logisticas(
    source_type: str | None = None,
    source_id: int | None = None,
    provider: str | None = None,
    state: str | None = None,
    conn: Any | None = None,
) -> list[dict[str, Any]]:
    """Lista operações logísticas com filtros opcionais."""
    filtros = []
    params: list[Any] = []
    if source_type:
        filtros.append("source_type = ?")
        params.append(str(source_type).strip().upper())
    if source_id is not None:
        filtros.append("source_id = ?")
        params.append(int(source_id))
    if provider:
        filtros.append("LOWER(TRIM(provider)) = ?")
        params.append(normalizar_provider_provider(provider))
    if state:
        filtros.append("state = ?")
        params.append(str(state).strip().upper())
    where = f"WHERE {' AND '.join(filtros)}" if filtros else ""

    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(
                f"SELECT * FROM operacoes_logisticas {where} ORDER BY id DESC",
                params,
            )
            return [
                _linha_para_dict(cur, row) for row in cur.fetchall()
            ]
    cur = conn.cursor()
    cur.execute(
        f"SELECT * FROM operacoes_logisticas {where} ORDER BY id DESC",
        params,
    )
    return [_linha_para_dict(cur, row) for row in cur.fetchall()]


def atualizar_operacao_logistica(
    operation_id: str, dados: dict[str, Any], conn: Any | None = None
) -> None:
    """Atualiza campos permitidos sem alterar o estado."""
    atual = obter_operacao_logistica(operation_id, conn=conn)
    if atual is None:
        raise ValueError("Operação logística não encontrada.")
    if "payload_hash" in dados and "payload_json" not in dados:
        raise ValueError("payload_hash só pode ser informado junto com payload_json.")
    _validar_alteracao_origem_pos_vinculo(atual, dados)

    atualizacoes: dict[str, Any] = {}
    for campo in _CAMPOS_OPERACAO_ATUALIZAVEIS:
        if campo not in dados:
            continue
        atualizacoes[campo] = _converter_operacao_valor(campo, dados.get(campo))
    if "payload_json" in dados:
        payload_json, payload_hash = _payload_operacao(dados.get("payload_json"))
        _validar_payload_hash_manual(dados.get("payload_hash"), payload_hash)
        atualizacoes["payload_json"] = payload_json
        atualizacoes["payload_hash"] = payload_hash
    if not atualizacoes:
        return
    atualizacoes["atualizado_em"] = _agora()
    set_clause = ", ".join(f"{campo} = ?" for campo in atualizacoes)
    valores = list(atualizacoes.values()) + [str(operation_id)]

    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(
                f"UPDATE operacoes_logisticas SET {set_clause} "
                f"WHERE operation_id = ?",
                valores,
            )
            conexao.commit()
        return
    cur = conn.cursor()
    cur.execute(
        f"UPDATE operacoes_logisticas SET {set_clause} WHERE operation_id = ?",
        valores,
    )


def avancar_operacao_logistica(
    operation_id: str,
    novo_estado: str,
    conn: Any | None = None,
    **extras: Any,
) -> None:
    """Avança o estado da operação validando a transição."""
    atual = obter_operacao_logistica(operation_id, conn=conn)
    if atual is None:
        raise ValueError("Operação logística não encontrada.")
    if "payload_hash" in extras and "payload_json" not in extras:
        raise ValueError("payload_hash só pode ser informado junto com payload_json.")
    _validar_alteracao_origem_pos_vinculo(atual, extras)

    estado_atual = str(atual.get("state") or "").strip().upper()
    destino = str(novo_estado or "").strip().upper()
    ok, msg = transicao_operacao_permitida(estado_atual, destino)
    if not ok:
        raise ValueError(msg)
    if destino == OPERACAO_VINCULADO:
        source_type_atual, source_id_atual = _origem_operacao(atual)
        if (
            source_type_atual not in _SOURCE_TYPES_VINCULAVEIS
            or source_id_atual is None
            or source_id_atual <= 0
        ):
            raise ValueError(
                "Vínculo exige source_type PDV ou OS e um source_id definitivo."
            )
        if "source_type" in extras:
            novo_source_type = str(extras.get("source_type") or "").strip().upper()
            if novo_source_type != source_type_atual:
                raise ValueError(
                    "Vínculo não permite alterar source_type para origem incompatível."
                )
        if "source_id" in extras:
            novo_source_id = _converter_source_id_positivo(extras.get("source_id"))
            if novo_source_id != source_id_atual:
                raise ValueError(
                    "Vínculo não permite alterar source_id para outra venda."
                )

    atualizacoes: dict[str, Any] = {"state": destino}
    for campo in _CAMPOS_OPERACAO_ATUALIZAVEIS:
        if campo in extras:
            atualizacoes[campo] = _converter_operacao_valor(campo, extras.get(campo))
    if destino == OPERACAO_VINCULADO:
        atualizacoes["source_type"] = source_type_atual
        atualizacoes["source_id"] = source_id_atual
    if "payload_json" in extras:
        payload_json, payload_hash = _payload_operacao(extras.get("payload_json"))
        _validar_payload_hash_manual(extras.get("payload_hash"), payload_hash)
        atualizacoes["payload_json"] = payload_json
        atualizacoes["payload_hash"] = payload_hash
    atualizacoes["atualizado_em"] = _agora()
    set_clause = ", ".join(f"{campo} = ?" for campo in atualizacoes)
    valores = list(atualizacoes.values()) + [str(operation_id), estado_atual]

    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(
                f"UPDATE operacoes_logisticas SET {set_clause} "
                f"WHERE operation_id = ? AND state = ?",
                valores,
            )
            if cur.rowcount != 1:
                conexao.rollback()
                raise ValueError(
                    "Estado da operação foi alterado concorrentemente."
                )
            conexao.commit()
        return
    cur = conn.cursor()
    cur.execute(
        f"UPDATE operacoes_logisticas SET {set_clause} "
        f"WHERE operation_id = ? AND state = ?",
        valores,
    )
    if cur.rowcount != 1:
        raise ValueError("Estado da operação foi alterado concorrentemente.")


def vincular_operacao_a_venda(
    operation_id: str, venda_id: int, conn: Any | None = None
) -> None:
    """Vincula a operação à venda definitiva na transação atual."""
    atual = obter_operacao_logistica(operation_id, conn=conn)
    if atual is None:
        raise ValueError("Operação logística não encontrada.")
    source_type_atual, source_id_atual = _origem_operacao(atual)
    venda_id_int = _converter_source_id_positivo(venda_id)

    if _operacao_vinculada(atual):
        if source_type_atual == _SOURCE_TYPE_PDV and source_id_atual == venda_id_int:
            return
        raise ValueError("Operação já vinculada a outra origem/venda.")

    if source_type_atual not in ("", _SOURCE_TYPE_PDV):
        raise ValueError("Operação possui source_type incompatível com PDV.")
    if source_id_atual is not None and source_id_atual != venda_id_int:
        raise ValueError("Operação já possui source_id de outra venda.")

    estado_atual = str(atual.get("state") or "").strip().upper()
    ok, msg = transicao_operacao_permitida(estado_atual, OPERACAO_VINCULADO)
    if not ok:
        raise ValueError(msg)

    agora = _agora()
    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(
                "UPDATE operacoes_logisticas "
                "SET source_type = ?, source_id = ?, state = ?, atualizado_em = ? "
                "WHERE operation_id = ? AND state = ? "
                "AND (source_id IS NULL OR source_id = ?) "
                "AND (source_type = '' OR source_type = ?)",
                (
                    _SOURCE_TYPE_PDV,
                    venda_id_int,
                    OPERACAO_VINCULADO,
                    agora,
                    str(operation_id),
                    estado_atual,
                    venda_id_int,
                    _SOURCE_TYPE_PDV,
                ),
            )
            if cur.rowcount != 1:
                conexao.rollback()
                raise ValueError(
                    "Estado ou origem da operação foram alterados concorrentemente."
                )
            conexao.commit()
        return
    cur = conn.cursor()
    cur.execute(
        "UPDATE operacoes_logisticas "
        "SET source_type = ?, source_id = ?, state = ?, atualizado_em = ? "
        "WHERE operation_id = ? AND state = ? "
        "AND (source_id IS NULL OR source_id = ?) "
        "AND (source_type = '' OR source_type = ?)",
        (
            _SOURCE_TYPE_PDV,
            venda_id_int,
            OPERACAO_VINCULADO,
            agora,
            str(operation_id),
            estado_atual,
            venda_id_int,
            _SOURCE_TYPE_PDV,
        ),
    )
    if cur.rowcount != 1:
        raise ValueError(
            "Estado ou origem da operação foram alterados concorrentemente."
        )


def vincular_operacao_a_os(
    operation_id: str, os_id: int, conn: Any | None = None
) -> None:
    """Vincula uma operação logística a uma O.S. definitiva."""
    atual = obter_operacao_logistica(operation_id, conn=conn)
    if atual is None:
        raise ValueError("Operação logística não encontrada.")
    source_type_atual, source_id_atual = _origem_operacao(atual)
    os_id_int = _converter_source_id_positivo(os_id)

    if _operacao_vinculada(atual):
        if source_type_atual == _SOURCE_TYPE_OS and source_id_atual == os_id_int:
            return
        raise ValueError("Operação já vinculada a outra origem/O.S.")

    if source_type_atual not in ("", _SOURCE_TYPE_OS):
        raise ValueError("Operação possui source_type incompatível com O.S.")
    if source_id_atual is not None and source_id_atual != os_id_int:
        raise ValueError("Operação já possui source_id de outra O.S.")

    estado_atual = str(atual.get("state") or "").strip().upper()
    ok, msg = transicao_operacao_permitida(estado_atual, OPERACAO_VINCULADO)
    if not ok:
        raise ValueError(msg)

    agora = _agora()
    parametros = (
        _SOURCE_TYPE_OS,
        os_id_int,
        OPERACAO_VINCULADO,
        agora,
        str(operation_id),
        estado_atual,
        os_id_int,
        _SOURCE_TYPE_OS,
    )
    sql = (
        "UPDATE operacoes_logisticas "
        "SET source_type = ?, source_id = ?, state = ?, atualizado_em = ? "
        "WHERE operation_id = ? AND state = ? "
        "AND (source_id IS NULL OR source_id = ?) "
        "AND (source_type = '' OR source_type = ?)"
    )
    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(sql, parametros)
            if cur.rowcount != 1:
                conexao.rollback()
                raise ValueError(
                    "Estado ou origem da operação foram alterados concorrentemente."
                )
            conexao.commit()
        return
    cur = conn.cursor()
    cur.execute(sql, parametros)
    if cur.rowcount != 1:
        raise ValueError(
            "Estado ou origem da operação foram alterados concorrentemente."
        )


def criar_envio(dados: dict[str, Any], conn: Any | None = None) -> int:
    """Insere um envio e retorna o id gerado."""
    def inserir(conexao):
        cur = conexao.cursor()
        cur.execute("PRAGMA table_info(envios)")
        colunas_tabela = {str(row[1]).lower() for row in cur.fetchall()}
        campos_existentes = [
            campo for campo in _CAMPOS_ENVIO if campo.lower() in colunas_tabela
        ]
        valores = [
            _converter_valor(campo, dados.get(campo))
            for campo in campos_existentes
        ]
        if "criado_em" in colunas_tabela:
            campos_existentes.append("criado_em")
            valores.append(agora)
        if "atualizado_em" in colunas_tabela:
            campos_existentes.append("atualizado_em")
            valores.append(agora)
        placeholders = ", ".join(["?"] * len(campos_existentes))
        cur.execute(
            f"INSERT INTO envios ({', '.join(campos_existentes)}) "
            f"VALUES ({placeholders})",
            valores,
        )
        return int(cur.lastrowid)

    agora = _agora()
    if conn is None:
        with config.get_db_connection() as conexao:
            resultado = inserir(conexao)
            conexao.commit()
            return resultado
    return inserir(conn)


def obter_envio(envio_id: int) -> dict[str, Any] | None:
    """Retorna um envio pelo id ou ``None``."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM envios WHERE id = ?", (int(envio_id),))
        row = cur.fetchone()
        if not row:
            return None
        colunas = [d[0] for d in cur.description]
        return dict(zip(colunas, row))


def obter_envio_por_id_externo(
    provider: str,
    provider_shipment_id: str,
    conn: Any | None = None,
) -> dict[str, Any] | None:
    """Retorna o envio já conhecido para o identificador externo."""
    provider_norm = normalizar_provider_provider(provider)
    externo_norm = str(provider_shipment_id or "").strip()
    if not provider_norm or not externo_norm:
        return None
    sql = (
        "SELECT * FROM envios "
        "WHERE LOWER(TRIM(provider)) = ? AND provider_shipment_id = ? "
        "ORDER BY id DESC"
    )
    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(sql, (provider_norm, externo_norm))
            return _linha_para_dict(cur, cur.fetchone())
    cur = conn.cursor()
    cur.execute(sql, (provider_norm, externo_norm))
    return _linha_para_dict(cur, cur.fetchone())


def verificar_envio_externo_livre(
    provider: str,
    provider_shipment_id: str,
    os_id: int,
    conn: Any | None = None,
) -> None:
    """Falha se o ID externo pertencer a outra O.S., inclusive sem índice único."""
    provider_norm = normalizar_provider_provider(provider)
    externo_norm = str(provider_shipment_id or "").strip()
    sql = (
        "SELECT os_id, provider FROM envios "
        "WHERE LOWER(TRIM(provider)) = ? AND provider_shipment_id = ? "
        "ORDER BY id"
    )
    if conn is None:
        with config.get_db_connection() as conexao:
            linhas = conexao.execute(sql, (provider_norm, externo_norm)).fetchall()
    else:
        linhas = conn.execute(sql, (provider_norm, externo_norm)).fetchall()
    if len(linhas) > 1:
        raise ValueError(
            "O identificador externo possui registros históricos ambíguos. "
            "Novos vínculos estão bloqueados até revisão segura."
        )
    if linhas and int(linhas[0][0] or 0) != int(os_id):
        raise ValueError(
            "Este envio externo já está vinculado a outra O.S. "
            "A operação foi preservada para tratamento seguro."
        )


def verificar_operacao_externa_livre(
    provider: str,
    provider_operation_id: str,
    os_id: int,
    operation_id: str,
    conn: Any | None = None,
) -> None:
    """Bloqueia ID externo já associado a outra operação/O.S."""
    provider_norm = normalizar_provider_provider(provider)
    externo_norm = str(provider_operation_id or "").strip()
    if not provider_norm or not externo_norm:
        return
    sql = (
        "SELECT operation_id, source_type, source_id "
        "FROM operacoes_logisticas "
        "WHERE LOWER(TRIM(provider)) = ? AND provider_operation_id = ? "
        "ORDER BY id"
    )
    if conn is None:
        with config.get_db_connection() as conexao:
            linhas = conexao.execute(sql, (provider_norm, externo_norm)).fetchall()
    else:
        linhas = conn.execute(sql, (provider_norm, externo_norm)).fetchall()
    fora = [
        row
        for row in linhas
        if str(row[0]) != str(operation_id)
        or str(row[1] or "").upper() != "OS"
        or int(row[2] or 0) != int(os_id)
    ]
    if fora or len(linhas) > 1:
        raise ValueError(
            "O identificador externo da operação já pertence a outro vínculo "
            "ou possui histórico ambíguo."
        )


def verificar_envio_externo_livre_para_origem(
    provider: str,
    provider_shipment_id: str,
    source_type: str,
    source_id: int | None,
    operation_id: str,
    conn: Any | None = None,
) -> None:
    """Bloqueia ID externo já associado a outro envio/origem."""
    provider_norm = normalizar_provider_provider(provider)
    externo_norm = str(provider_shipment_id or "").strip()
    if not provider_norm or not externo_norm:
        return
    sql = (
        "SELECT source_type, source_id, operation_id FROM envios "
        "WHERE LOWER(TRIM(provider)) = ? AND provider_shipment_id = ? "
        "ORDER BY id"
    )
    conexao = conn
    if conexao is None:
        with config.get_db_connection() as aberta:
            linhas = aberta.execute(sql, (provider_norm, externo_norm)).fetchall()
    else:
        linhas = conexao.execute(sql, (provider_norm, externo_norm)).fetchall()
    for row in linhas:
        mesma_origem = (
            str(row[0] or "").upper() == str(source_type or "").upper()
            and (
                row[1] == source_id
                or (row[1] in (None, "") and source_id is None)
            )
            and str(row[2] or "") == str(operation_id or "")
        )
        if not mesma_origem:
            raise ValueError(
                "Este envio externo já pertence a outra origem ou operação."
            )
    if len(linhas) > 1:
        raise ValueError("O identificador externo do envio é ambíguo.")


def verificar_operacao_externa_livre_para_origem(
    provider: str,
    provider_operation_id: str,
    source_type: str,
    source_id: int | None,
    operation_id: str,
    conn: Any | None = None,
) -> None:
    """Bloqueia ID externo já associado a outra operação logística."""
    provider_norm = normalizar_provider_provider(provider)
    externo_norm = str(provider_operation_id or "").strip()
    if not provider_norm or not externo_norm:
        return
    sql = (
        "SELECT source_type, source_id, operation_id "
        "FROM operacoes_logisticas "
        "WHERE LOWER(TRIM(provider)) = ? AND provider_operation_id = ? "
        "ORDER BY id"
    )
    if conn is None:
        with config.get_db_connection() as aberta:
            linhas = aberta.execute(sql, (provider_norm, externo_norm)).fetchall()
    else:
        linhas = conn.execute(sql, (provider_norm, externo_norm)).fetchall()
    for row in linhas:
        mesma_origem = (
            str(row[0] or "").upper() == str(source_type or "").upper()
            and (
                row[1] == source_id
                or (row[1] in (None, "") and source_id is None)
            )
            and str(row[2] or "") == str(operation_id or "")
        )
        if not mesma_origem:
            raise ValueError(
                "O identificador externo já pertence a outra operação."
            )
    if len(linhas) > 1:
        raise ValueError("O identificador externo da operação é ambíguo.")


def listar_envios(
    os_id: int | None = None,
    status_envio: str | None = None,
    provider: str | None = None,
    source_type: str | None = None,
    source_id: int | None = None,
) -> list[dict[str, Any]]:
    """Lista envios com filtros opcionais, mais recentes primeiro."""
    filtros = []
    params: list[Any] = []
    if os_id is not None:
        filtros.append("os_id = ?")
        params.append(int(os_id))
    if status_envio:
        filtros.append("status_envio = ?")
        params.append(status_envio)
    if provider:
        filtros.append("LOWER(TRIM(provider)) = ?")
        params.append(normalizar_provider_provider(provider))
    if source_type:
        filtros.append("source_type = ?")
        params.append(source_type)
    if source_id is not None:
        filtros.append("source_id = ?")
        params.append(int(source_id))

    where = f"WHERE {' AND '.join(filtros)}" if filtros else ""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT * FROM envios {where} ORDER BY id DESC",
            params,
        )
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def atualizar_envio(
    envio_id: int,
    dados: dict[str, Any],
    *,
    conn: Any | None = None,
) -> None:
    """Atualiza campos permitidos de um envio existente."""
    atualizacoes: dict[str, Any] = {}
    for campo in _CAMPOS_ENVIO:
        if campo not in dados:
            continue
        atualizacoes[campo] = _converter_valor(campo, dados.get(campo))

    if not atualizacoes:
        return

    atualizacoes["atualizado_em"] = _agora()
    set_clause = ", ".join(f"{k} = ?" for k in atualizacoes)
    valores = list(atualizacoes.values()) + [int(envio_id)]
    if conn is not None:
        cur = conn.cursor()
        cur.execute(f"UPDATE envios SET {set_clause} WHERE id = ?", valores)
        return
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(f"UPDATE envios SET {set_clause} WHERE id = ?", valores)
        conn.commit()


def atualizar_status_envio(
    envio_id: int,
    status_envio: str,
    *,
    conn: Any | None = None,
    **extras: Any,
) -> None:
    """Atualiza o status do envio e campos opcionais (ex.: codigo_rastreio)."""
    dados: dict[str, Any] = {"status_envio": status_envio}
    dados.update(extras)
    atualizar_envio(envio_id, dados, conn=conn)


def atualizar_origem_envio(
    envio_id: int,
    source_type: str,
    source_id: int,
    conn: Any | None = None,
) -> None:
    """Vincula um envio à origem definitiva (O.S. ou venda PDV)."""
    if conn is None:
        with config.get_db_connection() as conexao:
            cur = conexao.cursor()
            cur.execute(
                "UPDATE envios SET source_type = ?, source_id = ?, atualizado_em = ? WHERE id = ?",
                (
                    str(source_type or "").strip().upper(),
                    int(source_id),
                    _agora(),
                    int(envio_id),
                ),
            )
            conexao.commit()
        return
    cur = conn.cursor()
    cur.execute(
        "UPDATE envios SET source_type = ?, source_id = ?, atualizado_em = ? WHERE id = ?",
        (
            str(source_type or "").strip().upper(),
            int(source_id),
            _agora(),
            int(envio_id),
        ),
    )


def excluir_envio(envio_id: int) -> None:
    """Remove um envio pelo id."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM envios WHERE id = ?", (int(envio_id),))
        conn.commit()


# ---------------------------------------------------------------------------
#  Eventos de envio (idempotentes)
# ---------------------------------------------------------------------------

def registrar_evento(
    provider: str,
    event_id: str,
    status: str = "",
    payload_json: str = "",
    *,
    conn: Any | None = None,
    processado: int = 0,
) -> bool:
    """Registra um evento. Retorna ``True`` se inserido, ``False`` se duplicado.

    Rejeita ``provider`` vazio e ``event_id`` vazio/somente espaços com
    ``ValueError`` (nada é persistido). A idempotência é resolvida pelo próprio
    banco: primeiro localiza a chave normalizada; se uma corrida gerar um
    conflito de integridade, ela só é convertida em duplicidade quando a
    chave normalizada já existir. Outras violações propagam normalmente.
    """
    provider_norm = normalizar_provider_provider(provider)
    event_id_norm = str(event_id or "").strip()
    if not provider_norm:
        raise ValueError("provider é obrigatório para registrar evento.")
    if not event_id_norm:
        raise ValueError("event_id é obrigatório para registrar evento.")

    if conn is None:
        with config.get_db_connection() as conexao:
            created = registrar_evento(
                provider_norm,
                event_id_norm,
                status,
                payload_json,
                conn=conexao,
                processado=processado,
            )
            if created:
                conexao.commit()
            return created

    agora = _agora()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT 1 FROM envios_eventos
        WHERE LOWER(TRIM(provider)) = ? AND event_id = ?
        LIMIT 1
        """,
        (provider_norm, event_id_norm),
    )
    if cur.fetchone():
        return False
    cur.execute("SAVEPOINT frs_registrar_evento")
    try:
        cur.execute(
            """
            INSERT INTO envios_eventos (
                provider, event_id, status, payload_json, recebido_em, processado
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                provider_norm,
                event_id_norm,
                str(status or ""),
                str(payload_json or ""),
                agora,
                int(bool(processado)),
            ),
        )
    except sqlite3.IntegrityError:
        cur.execute("ROLLBACK TO SAVEPOINT frs_registrar_evento")
        cur.execute("RELEASE SAVEPOINT frs_registrar_evento")
        cur.execute(
            """
            SELECT 1 FROM envios_eventos
            WHERE LOWER(TRIM(provider)) = ? AND event_id = ?
            LIMIT 1
            """,
            (provider_norm, event_id_norm),
        )
        if cur.fetchone():
            return False
        raise
    else:
        afetadas = cur.rowcount
        cur.execute("RELEASE SAVEPOINT frs_registrar_evento")
        return afetadas == 1


def vincular_evento_envio(
    provider: str,
    event_id: str,
    envio_id: int | None,
    *,
    conn: Any | None = None,
) -> bool:
    """Vincula um evento já persistido a um envio, quando ainda não vinculado."""
    provider_norm = normalizar_provider_provider(provider)
    event_id_norm = str(event_id or "").strip()
    if envio_id is None or not provider_norm or not event_id_norm:
        return False
    if conn is None:
        with config.get_db_connection() as conexao:
            return vincular_evento_envio(
                provider_norm, event_id_norm, int(envio_id), conn=conexao
            )
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(envios_eventos)")
    colunas_eventos = {str(row[1]).lower() for row in cur.fetchall()}
    if "envio_id" not in colunas_eventos:
        cur.execute("ALTER TABLE envios_eventos ADD COLUMN envio_id INTEGER")
    cur.execute(
        """
        UPDATE envios_eventos
        SET envio_id = ?
        WHERE LOWER(TRIM(provider)) = ?
          AND event_id = ?
          AND (envio_id IS NULL OR envio_id <> ?)
        """,
        (int(envio_id), provider_norm, event_id_norm, int(envio_id)),
    )
    return cur.rowcount > 0


def vincular_evento_por_operacao(
    provider: str,
    provider_operation_id: str,
    event_id: str,
    *,
    conn: Any | None = None,
) -> bool:
    """Resolve o envio pelo ``provider_operation_id`` e vincula o evento a ele."""
    provider_norm = normalizar_provider_provider(provider)
    operacao_norm = str(provider_operation_id or "").strip()
    if not provider_norm or not operacao_norm:
        return False
    if conn is None:
        with config.get_db_connection() as conexao:
            return vincular_evento_por_operacao(
                provider_norm, operacao_norm, event_id, conn=conexao
            )
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id
        FROM envios
        WHERE LOWER(TRIM(provider)) = ?
          AND TRIM(COALESCE(provider_shipment_id, '')) = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (provider_norm, operacao_norm),
    )
    row = cur.fetchone()
    if not row:
        return False
    return vincular_evento_envio(
        provider_norm, str(event_id or "").strip(), int(row[0]), conn=conn
    )


def listar_eventos_envio(envio_id: int) -> list[dict[str, Any]]:
    """Lista os eventos de rastreio vinculados a um envio, em ordem cronológica."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, provider, event_id, status, payload_json, recebido_em, processado
            FROM envios_eventos
            WHERE envio_id = ?
            ORDER BY id ASC
            """,
            (int(envio_id),),
        )
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def listar_eventos(processado: int | None = None, provider: str | None = None) -> list[dict[str, Any]]:
    """Lista eventos, opcionalmente por processamento e/ou provider."""
    filtros = []
    params: list[Any] = []
    if processado is not None:
        filtros.append("processado = ?")
        params.append(int(processado))
    if provider:
        filtros.append("LOWER(TRIM(provider)) = ?")
        params.append(normalizar_provider_provider(provider))
    where = f"WHERE {' AND '.join(filtros)}" if filtros else ""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM envios_eventos {where} ORDER BY id ASC", params)
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def marcar_evento_processado(evento_id: int) -> None:
    """Marca um evento como processado."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE envios_eventos SET processado = 1 WHERE id = ?",
            (int(evento_id),),
        )
        conn.commit()


# ---------------------------------------------------------------------------
#  Configurações NÃO secretas
# ---------------------------------------------------------------------------

def obter_config(chave: str, default: str = "") -> str:
    """Retorna o valor de uma configuração não secreta."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT valor FROM config_logistica WHERE chave = ?", (str(chave),))
        row = cur.fetchone()
    return row[0] if row and row[0] is not None else default


def definir_config(chave: str, valor: str) -> None:
    """Grava/atualiza uma configuração não secreta (nunca token/senha)."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO config_logistica (chave, valor) VALUES (?, ?)
            ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor
            """,
            (str(chave), "" if valor is None else str(valor)),
        )
        conn.commit()


def listar_config() -> list[dict[str, Any]]:
    """Lista todas as configurações não secretas."""
    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT chave, valor FROM config_logistica ORDER BY chave")
        colunas = [d[0] for d in cur.description]
        return [dict(zip(colunas, row)) for row in cur.fetchall()]