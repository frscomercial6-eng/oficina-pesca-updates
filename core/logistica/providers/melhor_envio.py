# -*- coding: utf-8 -*-
"""Adapter Melhor Envio."""

from __future__ import annotations

from typing import Any

from ..credentials import obter_base_url, obter_token, obter_user_agent
from infra.central_oauth import GerenciadorOAuth, OAuthError
from .base import (
    ErroProvedor,
    ErroProvedorLocal,
    ProvedorBase,
    requer_licenca_logistica,
)
from .http import requisitar_json


def _volumes(volumes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "height": float(v["altura_cm"]),
            "width": float(v["largura_cm"]),
            "length": float(v["comprimento_cm"]),
            "weight": float(v["peso_kg"]),
        }
        for v in volumes
    ]


def _produtos(volumes: list[dict[str, Any]], valor: float) -> list[dict[str, Any]]:
    if len(volumes) <= 1:
        return [
            {
                "name": "Conteúdo da remessa",
                "quantity": 1,
                "unitary_value": float(valor or 0),
            }
        ]
    return [
        {
            "name": f"Volume {indice}",
            "quantity": 1,
            "unitary_value": float(valor or 0) / len(volumes),
        }
        for indice in range(1, len(volumes) + 1)
    ]


def _assinatura_volumes(volumes: list[dict[str, Any]]) -> list[tuple[float, ...]]:
    try:
        return [
            (
                float(volume["peso_kg"]),
                float(volume["altura_cm"]),
                float(volume["largura_cm"]),
                float(volume["comprimento_cm"]),
                int(volume.get("quantity") or volume.get("quantidade") or 1),
            )
            for volume in volumes
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroProvedorLocal(
            "Volumes informados para a contratação são inválidos."
        ) from exc


def _volumes_contratados(
    envio: dict[str, Any], cotacao: dict[str, Any]
) -> list[dict[str, Any]]:
    volumes = list(envio.get("volumes") or [])
    cotados = list(
        cotacao.get("volumes_cotados") or cotacao.get("volumes") or []
    )
    if not volumes:
        raise ErroProvedorLocal("Envio sem volumes.")
    if not cotados:
        raise ErroProvedorLocal(
            "A cotação selecionada não preserva os volumes cotados. "
            "Realize uma nova cotação."
        )
    if _assinatura_volumes(volumes) != _assinatura_volumes(cotados):
        raise ErroProvedorLocal(
            "Os volumes da contratação divergem da cotação selecionada. "
            "Realize uma nova cotação."
        )
    return volumes


def _cep_normalizado(valor: Any) -> str:
    return "".join(c for c in str(valor or "") if c.isdigit())


def _validar_contrato_cotado(
    envio: dict[str, Any], cotacao: dict[str, Any]
) -> None:
    remetente = dict(envio.get("remetente") or {})
    destinatario = dict(envio.get("destinatario") or {})
    origem_atual = _cep_normalizado(remetente.get("postal_code"))
    destino_atual = _cep_normalizado(destinatario.get("postal_code"))
    origem_cotada = _cep_normalizado(cotacao.get("origem_cep"))
    destino_cotado = _cep_normalizado(cotacao.get("destino_cep"))
    if not origem_cotada or not destino_cotado:
        raise ErroProvedorLocal(
            "A cotação selecionada não preserva a rota cotada. "
            "Realize uma nova cotação."
        )
    if origem_atual != origem_cotada or destino_atual != destino_cotado:
        raise ErroProvedorLocal(
            "A rota de origem ou destino foi alterada. Realize uma nova cotação."
        )
    if str(cotacao.get("provider") or "") != selfnome:
        raise ErroProvedorLocal("A cotação pertence a outro provedor.")
    if int(cotacao.get("service_id") or 0) != int(
        cotacao.get("service_id_cotado") or cotacao.get("service_id") or 0
    ):
        raise ErroProvedorLocal(
            "O serviço selecionado foi alterado. Realize uma nova cotação."
        )
    if "valor_segurado" not in cotacao:
        raise ErroProvedorLocal(
            "A cotação não formaliza o valor declarado. Realize uma nova cotação."
        )
    valor_segurado = float(envio.get("valor_segurado") or 0)
    valor_cotado = float(cotacao.get("valor_segurado") or 0)
    if valor_segurado != 0 or valor_cotado != 0:
        raise ErroProvedorLocal(
            "Valor declarado diferente de zero exige atualização explícita "
            "do contrato logístico."
        )


selfnome = "melhor_envio"


def _custo_contratacao(info: dict[str, Any]) -> float | None:
    for chave in (
        "paid_amount",
        "charged_amount",
        "total_paid",
        "price",
        "custom_price",
    ):
        valor = info.get(chave)
        if valor in (None, ""):
            continue
        try:
            return float(valor)
        except (TypeError, ValueError):
            continue
    return None


class MelhorEnvioProvedor(ProvedorBase):
    nome = "melhor_envio"

    def __init__(self, oficina_id: str | None = None) -> None:
        self._oficina_id = str(oficina_id or "").strip() or None

    def _headers(self) -> tuple[str, str]:
        token = self._obter_token()
        if not token:
            raise ErroProvedorLocal("Token Melhor Envio não configurado.")
        return token, obter_user_agent()

    def _obter_token(self) -> str:
        if self._oficina_id:
            try:
                return GerenciadorOAuth().obter_token_acesso(self._oficina_id, "melhor_envio") or ""
            except OAuthError:
                return ""
        return obter_token(self.nome)

    @requer_licenca_logistica
    def cotar(self, dados: dict[str, Any]) -> list[dict[str, Any]]:
        token, user_agent = self._headers()
        volumes = list(dados.get("volumes") or [])
        if not volumes:
            raise ErroProvedor("Informe ao menos um volume para cotação.")
        valor = float(dados.get("valor_segurado") or 0)
        payload = {
            "from": {"postal_code": str(dados.get("origem_cep") or "").strip()},
            "to": {"postal_code": str(dados.get("destino_cep") or "").strip()},
            "products": _produtos(volumes, valor),
            "options": {
                "receipt": bool(dados.get("aviso_recebimento")),
                "own_hand": bool(dados.get("mao_propria")),
                "insurance_value": valor,
            },
        }
        resposta = requisitar_json(
            "POST",
            f"{obter_base_url(self.nome)}/api/v2/me/shipment/calculate",
            token,
            payload,
            user_agent,
        )
        if not isinstance(resposta, list):
            raise ErroProvedor("Resposta inesperada do Melhor Envio.", payload=resposta)

        cotacoes: list[dict[str, Any]] = []
        for item in resposta:
            if not isinstance(item, dict):
                continue
            preco = item.get("custom_price", item.get("price"))
            if preco is None:
                continue
            cotacoes.append(
                {
                    "provider": self.nome,
                    "provider_quote_id": str(item.get("id") or ""),
                    "service_id": int(item.get("service_id") or 0),
                    "service_id_cotado": int(item.get("service_id") or 0),
                    "transportadora": str((item.get("company") or {}).get("name") or ""),
                    "servico": str(item.get("service") or item.get("name") or ""),
                    "valor_cotado": float(preco or 0),
                    "prazo_dias": int(
                        item.get("custom_delivery_time", item.get("delivery_time")) or 0
                    ),
                    "volumes": volumes,
                    "volumes_cotados": [dict(item) for item in volumes],
                    "origem_cep": str(dados.get("origem_cep") or "").strip(),
                    "destino_cep": str(dados.get("destino_cep") or "").strip(),
                    "valor_segurado": float(dados.get("valor_segurado") or 0),
                    "raw": item,
                }
            )
        if not cotacoes:
            raise ErroProvedor("Nenhum serviço disponível para a cotação.", payload=resposta)
        return cotacoes

    @requer_licenca_logistica
    def criar_etiqueta(self, envio: dict[str, Any]) -> dict[str, Any]:
        token, user_agent = self._headers()
        cotacao = dict(envio.get("cotacao") or {})
        volumes = _volumes_contratados(envio, cotacao)
        _validar_contrato_cotado(envio, cotacao)
        service_id = int(cotacao.get("service_id") or 0)
        if service_id <= 0:
            raise ErroProvedorLocal("Cotação sem serviço válido.")
        valor = float(envio.get("valor_segurado") or 0)
        payload = {
            "service": service_id,
            "from": dict(envio.get("remetente") or {}),
            "to": dict(envio.get("destinatario") or {}),
            "products": envio.get("produtos") or _produtos(volumes, valor),
            "volumes": _volumes(volumes),
            "options": {
                "platform": "OficinaPesca",
                "insurance_value": valor,
                "receipt": bool(envio.get("aviso_recebimento")),
                "own_hand": bool(envio.get("mao_propria")),
                "reverse": False,
                "non_commercial": not bool(envio.get("nota_fiscal")),
                "tags": [
                    {
                        "tag": str(envio.get("referencia") or envio.get("os_id") or ""),
                        "url": None,
                    }
                ],
            },
        }
        if envio.get("nota_fiscal"):
            payload["options"]["invoice"] = {"key": str(envio.get("nota_fiscal"))}

        base = obter_base_url(self.nome)
        carrinho = requisitar_json(
            "POST", f"{base}/api/v2/me/cart", token, payload, user_agent
        )
        order_id = str((carrinho or {}).get("id") or "")
        if not order_id:
            raise ErroProvedor("Melhor Envio não retornou identificador da etiqueta.", payload=carrinho)
        checkpoint = envio.get("_registrar_checkpoint")

        def registrar_checkpoint(etapa: str) -> None:
            if not callable(checkpoint):
                return
            try:
                checkpoint(
                    etapa, {"provider_operation_id": order_id}
                )
            except Exception as exc:
                raise ErroProvedor(
                    "Não foi possível preservar o checkpoint externo.",
                    payload={"provider_operation_id": order_id},
                ) from exc

        registrar_checkpoint("CARRINHO_CRIADO")
        registrar_checkpoint("CHECKOUT_INICIADO")
        try:
            requisitar_json(
                "POST",
                f"{base}/api/v2/me/shipment/checkout",
                token,
                {"orders": [order_id]},
                user_agent,
            )
            registrar_checkpoint("CHECKOUT_CONFIRMADO")
            registrar_checkpoint("CONSULTA_INICIADA")
            info = requisitar_json(
                "GET",
                f"{base}/api/v2/me/cart/{order_id}",
                token,
                user_agent=user_agent,
            )
        except Exception as exc:
            raise ErroProvedor(
                str(exc), payload={"provider_operation_id": order_id}
            ) from exc
        if not isinstance(info, dict):
            info = {}
        custo_confirmado = _custo_contratacao(info)
        custo_estimado = float(cotacao.get("valor_cotado") or 0)
        return {
            "provider": self.nome,
            "provider_shipment_id": order_id,
            "transportadora": str(cotacao.get("transportadora") or info.get("company") or ""),
            "servico": str(cotacao.get("servico") or info.get("service") or ""),
            "codigo_rastreio": str(info.get("tracking") or info.get("self_tracking") or ""),
            "tracking_url": str(info.get("tracking_url") or ""),
            "valor_cotado": float(cotacao.get("valor_cotado") or 0),
            "valor_cobrado_cliente": float(envio.get("valor_cobrado_cliente") or 0),
            "custo_estimado": custo_estimado,
            "custo_real_transportadora": (
                custo_confirmado if custo_confirmado is not None else 0.0
            ),
            "custo_confirmado_estado": (
                "CONFIRMADO" if custo_confirmado is not None else "NAO_INFORMADO"
            ),
            "custo_confirmado_origem": (
                "CART_INFO" if custo_confirmado is not None else "COTACAO"
            ),
            "resultado_frete": (
                float(envio.get("valor_cobrado_cliente") or 0) - custo_confirmado
                if custo_confirmado is not None
                else None
            ),
            "status_envio": str(info.get("status") or "CONTRATADO").upper(),
            "payload_json": info,
        }

    @requer_licenca_logistica
    def rastrear(self, envio: dict[str, Any]) -> dict[str, Any]:
        token, user_agent = self._headers()
        order_id = str(envio.get("provider_shipment_id") or "")
        if not order_id:
            raise ErroProvedor("Envio sem identificador Melhor Envio.")
        resposta = requisitar_json(
            "POST",
            f"{obter_base_url(self.nome)}/api/v2/me/shipment/tracking",
            token,
            {"orders": [order_id]},
            user_agent,
        )
        if not isinstance(resposta, dict):
            resposta = {}
        info = resposta.get(order_id) or resposta.get("data") or {}
        if not isinstance(info, dict):
            info = {}
        return {
            "provider": self.nome,
            "provider_shipment_id": str(
                info.get("id") or info.get("order_id") or ""
            ),
            "status": str(info.get("status") or envio.get("status_envio") or "").upper(),
            "codigo_rastreio": str(
                info.get("tracking") or info.get("melhorenvio_tracking") or envio.get("codigo_rastreio") or ""
            ),
            "eventos": [],
            "raw": resposta,
        }

    @requer_licenca_logistica
    def cancelar(self, envio: dict[str, Any]) -> dict[str, Any]:
        """Cancelamento externo Melhor Envio.

        BLOQUEIO: nenhum endpoint de cancelamento documentado para o Melhor
        Envio foi encontrado no escopo deste repositório. Implementar somente
        quando a documentação oficial da API estiver disponível. Até lá, apenas
        o cancelamento local (via ``os_integration.cancelar_reserva_pendente_os``)
        está disponível.
        """
        raise ErroProvedorLocal(
            "Cancelamento externo Melhor Envio indisponível: endpoint de "
            "cancelamento não documentado no escopo do projeto. Use apenas "
            "cancelamento local."
        )