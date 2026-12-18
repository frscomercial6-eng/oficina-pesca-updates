# -*- coding: utf-8 -*-
"""Recuperação, visualização e preparação para impressão de etiquetas de frete.

Fornece funções puras para obter dados de etiqueta (tracking_url, PDF/ZPL,
informações do envio) a partir do resultado de ``criar_etiqueta`` dos provedores
e do registro local em ``envios``. Não envia dados a impressora fisicamente;
retorna os dados e a URL/endpoint para que a camada de UI faça a impressão.
"""

from __future__ import annotations

import json
from typing import Any


def extrair_dados_etiqueta(resultado_etiqueta: dict[str, Any]) -> dict[str, Any]:
    """Extrai dados de etiqueta do resultado de ``criar_etiqueta``.

    Retorna dict com:
      - ``provider_shipment_id``: ID do envio no provedor
      - ``codigo_rastreio``: código de rastreamento
      - ``tracking_url``: URL para visualização/impressão da etiqueta
      - ``transportadora``: nome da transportadora
      - ``servico``: serviço contratado
      - ``valor_cotado``: valor cotado do frete
      - ``custo_real_transportadora``: custo confirmado (quando disponível)
      - ``status_envio``: status atual no provedor
      - ``label_disponivel``: True se há URL de etiqueta
      - ``raw``: payload bruto do provedor
    """
    if not isinstance(resultado_etiqueta, dict):
        return {
            "provider_shipment_id": "",
            "codigo_rastreio": "",
            "tracking_url": "",
            "transportadora": "",
            "servico": "",
            "valor_cotado": 0.0,
            "custo_real_transportadora": 0.0,
            "custo_confirmado_estado": "",
            "custo_confirmado_origem": "",
            "status_envio": "",
            "label_disponivel": False,
            "raw": {},
        }

    tracking_url = str(
        resultado_etiqueta.get("tracking_url") or ""
    ).strip()
    return {
        "provider_shipment_id": str(
            resultado_etiqueta.get("provider_shipment_id") or ""
        ),
        "codigo_rastreio": str(
            resultado_etiqueta.get("codigo_rastreio") or ""
        ),
        "tracking_url": tracking_url,
        "transportadora": str(resultado_etiqueta.get("transportadora") or ""),
        "servico": str(resultado_etiqueta.get("servico") or ""),
        "valor_cotado": float(resultado_etiqueta.get("valor_cotado") or 0),
        "custo_real_transportadora": float(
            resultado_etiqueta.get("custo_real_transportadora") or 0
        ),
        "custo_confirmado_estado": str(
            resultado_etiqueta.get("custo_confirmado_estado") or ""
        ),
        "custo_confirmado_origem": str(
            resultado_etiqueta.get("custo_confirmado_origem") or ""
        ),
        "status_envio": str(resultado_etiqueta.get("status_envio") or ""),
        "label_disponivel": bool(tracking_url),
        "raw": resultado_etiqueta.get("payload_json") or {},
    }


def montar_resumo_etiqueta(dados_etiqueta: dict[str, Any]) -> str:
    """Monta um resumo legível da etiqueta para exibição na UI."""
    linhas = [
        f"Provedor: {dados_etiqueta.get('provider', '—')}",
        f"ID do envio: {dados_etiqueta.get('provider_shipment_id', '—')}",
        f"Transportadora: {dados_etiqueta.get('transportadora', '—')}",
        f"Serviço: {dados_etiqueta.get('servico', '—')}",
        f"Código de rastreio: {dados_etiqueta.get('codigo_rastreio', '—')}",
        f"Status: {dados_etiqueta.get('status_envio', '—')}",
        f"Valor cotado: R$ {dados_etiqueta.get('valor_cotado', 0):.2f}",
        f"Etiqueta disponível: {'Sim' if dados_etiqueta.get('label_disponivel') else 'Não'}",
    ]
    if dados_etiqueta.get("tracking_url"):
        linhas.append(f"URL da etiqueta: {dados_etiqueta['tracking_url']}")
    return "\n".join(linhas)


def preparar_payload_etiqueta_envio(
    envio: dict[str, Any], resultado_etiqueta: dict[str, Any]
) -> dict[str, Any]:
    """Prepara os dados do envio para persistência após criação de etiqueta.

    Combina dados do envio local com o resultado externo do provedor, prontos
    para serem gravados via ``criar_envio`` / ``atualizar_envio``.
    """
    dados = dict(envio or {})
    dados.update(
        {
            "provider_shipment_id": str(
                resultado_etiqueta.get("provider_shipment_id") or ""
            ),
            "codigo_rastreio": str(
                resultado_etiqueta.get("codigo_rastreio") or ""
            ),
            "tracking_url": str(
                resultado_etiqueta.get("tracking_url") or ""
            ),
            "transportadora": str(
                resultado_etiqueta.get("transportadora") or ""
            ),
            "servico": str(resultado_etiqueta.get("servico") or ""),
            "valor_cotado": float(
                resultado_etiqueta.get("valor_cotado") or 0
            ),
            "custo_real_transportadora": float(
                resultado_etiqueta.get("custo_real_transportadora") or 0
            ),
            "custo_estimado": float(
                resultado_etiqueta.get("custo_estimado") or 0
            ),
            "custo_confirmado_estado": str(
                resultado_etiqueta.get("custo_confirmado_estado") or ""
            ),
            "custo_confirmado_origem": str(
                resultado_etiqueta.get("custo_confirmado_origem") or ""
            ),
            "status_envio": str(
                resultado_etiqueta.get("status_envio") or "ETIQUETA_GERADA"
            ),
            "label_url": str(
                resultado_etiqueta.get("tracking_url") or ""
            ),
            "payload_json": json.dumps(
                resultado_etiqueta.get("payload_json") or {},
                ensure_ascii=False,
                sort_keys=True,
            ),
        }
    )
    return dados
