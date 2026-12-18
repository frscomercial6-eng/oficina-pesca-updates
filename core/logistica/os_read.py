# -*- coding: utf-8 -*-
"""Consulta SOMENTE LEITURA de Ordens de Serviço para o módulo FRS Logística.

Permite recuperar os dados de uma O.S. existente (``orcamentos_aguardo``) e os
envios logísticos vinculados (``envios.os_id``), sem alterar qualquer dado da
Oficina. Não executa migrations, não grava e não cria índices/chaves.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import config
from config import get_logger
from core.logistica.repository import listar_envios

logger = get_logger()


def _texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _assinatura_equipamento(dados: dict[str, Any]) -> str:
    """Impressão digital determinística (SHA-256) dos dados relevantes.

    Usa serialização JSON canônica (chaves ordenadas, sem espaços) e
    ``hashlib.sha256``. Não utiliza ``hash()`` do Python.
    """
    canonico = json.dumps(
        dados, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _itens_equipamento(equipamento: Any) -> list[Any]:
    """Preserva os itens originais associados ao equipamento (sem normalizar)."""
    if not isinstance(equipamento, dict):
        return []
    itens = equipamento.get("itens")
    return list(itens) if isinstance(itens, (list, tuple)) else []


def _equipamentos_da_os(os_dados: dict[str, Any], adicionais: dict[str, Any],
                        itens_legados: list[Any]) -> list[dict[str, Any]]:
    """Normaliza os equipamentos da O.S. sem alterar os dados originais.

    - Lê ``dados_adicionais.equipamentos`` (lista) preservando a ordem.
    - Para O.S. legadas sem a estrutura, cria um único equipamento implícito.
    - ``ref`` é posicional (``equip-0``); não há identificador permanente.
    """
    equipamentos = adicionais.get("equipamentos") if isinstance(adicionais, dict) else None
    if isinstance(equipamentos, (list, tuple)) and equipamentos:
        resultado: list[dict[str, Any]] = []
        for indice, equipamento in enumerate(equipamentos):
            descricao = _texto(
                equipamento.get("equipamento") if isinstance(equipamento, dict) else ""
            )
            defeito = _texto(
                equipamento.get("defeito") if isinstance(equipamento, dict) else ""
            )
            itens = _itens_equipamento(equipamento)
            resultado.append(
                {
                    "ref": f"equip-{indice}",
                    "descricao": descricao,
                    "defeito": defeito,
                    "itens": itens,
                    "assinatura": _assinatura_equipamento(
                        {"descricao": descricao, "defeito": defeito, "itens": itens}
                    ),
                }
            )
        return resultado

    # O.S. legada: um único equipamento implícito.
    descricao = _texto(os_dados.get("equipamento"))
    defeito = _texto(os_dados.get("defeito"))
    itens = list(itens_legados)
    return [
        {
            "ref": "equip-0",
            "descricao": descricao,
            "defeito": defeito,
            "itens": itens,
            "assinatura": _assinatura_equipamento(
                {"descricao": descricao, "defeito": defeito, "itens": itens}
            ),
        }
    ]

#: Campos da O.S. necessários para preparar uma expedição.
_CAMPOS_OS = (
    "id",
    "cliente",
    "telefone_cliente_whatsapp",
    "equipamento",
    "defeito",
    "resumo_equipamento_defeito",
    "status",
    "status_entrega",
    "valor_total",
    "data",
    "data_finalizacao",
    "data_entrega",
    "itens_detalhes",
    "dados_adicionais",
)


def _json_seguro(valor: Any, esperado: type) -> Any:
    """Interpreta ``valor`` como JSON de forma segura.

    Retorna uma estrutura vazia do tipo esperado (``dict``/``list``) quando o
    valor é ``None``, inválido ou de tipo incompatível. Nunca levanta exceção.
    """
    if valor is None:
        return esperado()
    if isinstance(valor, esperado):
        return valor
    try:
        dados = json.loads(str(valor))
    except (TypeError, ValueError):
        return esperado()
    return dados if isinstance(dados, esperado) else esperado()


def _normalizar_os_id(os_id: Any) -> int | None:
    """Converte ``os_id`` em inteiro positivo, ou ``None`` se inválido.

    Rejeita booleanos, floats (inclusive 10.0), zero, negativos, strings vazias
    e textos não numéricos. Strings com espaços são aceitas após ``strip``.
    """
    if isinstance(os_id, bool):
        return None
    if isinstance(os_id, int):
        return os_id if os_id > 0 else None
    if isinstance(os_id, str):
        texto = os_id.strip()
        if not texto or not texto.isdigit():
            return None
        valor = int(texto)
        return valor if valor > 0 else None
    return None


def obter_os_para_logistica(os_id: Any) -> dict | None:
    """Retorna os dados de uma O.S. para a Logística, ou ``None`` se não existir.

    A consulta é exclusivamente de leitura (SELECT) e parametrizada. O retorno
    preserva os dados originais em ``os`` (incluindo os JSON brutos) e acrescenta
    o endereço extraído, os itens interpretados e os envios vinculados.
    """
    oid = _normalizar_os_id(os_id)
    if oid is None:
        return None

    with config.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT {', '.join(_CAMPOS_OS)} FROM orcamentos_aguardo WHERE id = ?",
            (oid,),
        )
        row = cur.fetchone()
        if not row:
            return None
        colunas = [desc[0] for desc in cur.description]

    os_dados: dict[str, Any] = dict(zip(colunas, row))
    adicionais = _json_seguro(os_dados.get("dados_adicionais"), dict)
    itens = _json_seguro(os_dados.get("itens_detalhes"), list)

    return {
        "os": os_dados,
        "cliente_endereco": str(adicionais.get("cliente_endereco") or "").strip(),
        "itens": itens,
        "equipamentos": _equipamentos_da_os(os_dados, adicionais, itens),
        "envios": listar_envios(os_id=oid),
    }