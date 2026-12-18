# -*- coding: utf-8 -*-
"""Adapter SuperFrete."""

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


_SERVICOS = {
    1: "PAC",
    2: "SEDEX",
    3: "JADLOG",
    17: "MINI_ENVIO",
    31: "LOGGI",
    33: "J&T",
}


def _primeiro_volume(volumes: list[dict[str, Any]]) -> dict[str, Any]:
    if not volumes:
        raise ErroProvedorLocal("Informe ao menos um volume para cotação.")
    volume = volumes[0]
    return {
        "height": float(volume["altura_cm"]),
        "width": float(volume["largura_cm"]),
        "length": float(volume["comprimento_cm"]),
        "weight": float(volume["peso_kg"]),
    }


def _produtos(volumes: list[dict[str, Any]], valor: float) -> list[dict[str, Any]]:
    if len(volumes) <= 1:
        return []
    return [
        {
            "height": float(v["altura_cm"]),
            "width": float(v["largura_cm"]),
            "length": float(v["comprimento_cm"]),
            "weight": float(v["peso_kg"]),
            "quantity": int(v.get("quantity") or v.get("quantidade") or 1),
        }
        for v in volumes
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
        cotacao.get("volumes_cotados")
        or cotacao.get("volumes")
        or []
    )
    if not volumes:
        raise ErroProvedorLocal("Informe ao menos um volume para contratar.")
    if cotados and _assinatura_volumes(volumes) != _assinatura_volumes(cotados):
        raise ErroProvedorLocal(
            "Os volumes da contratação divergem da cotação selecionada."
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


selfnome = "superfrete"


def _custo_contratacao(info: dict[str, Any]) -> float | None:
    for chave in ("paid_amount", "charged_amount", "total_paid", "total", "price"):
        valor = info.get(chave)
        if valor in (None, ""):
            continue
        try:
            return float(valor)
        except (TypeError, ValueError):
            continue
    return None


class SuperFreteProvedor(ProvedorBase):
    nome = "superfrete"

    def __init__(self, oficina_id: str | None = None) -> None:
        self._oficina_id = str(oficina_id or "").strip() or None

    def _headers(self) -> tuple[str, str]:
        token = self._obter_token()
        if not token:
            raise ErroProvedorLocal("Token SuperFrete não configurado.")
        return token, obter_user_agent()

    def _obter_token(self) -> str:
        if self._oficina_id:
            # OAuth via Central (token renovado no servidor); o desktop nunca
            # acessa o Supabase diretamente. Sem identidade, cai para o local.
            try:
                from config import obter_configuracao_central_desktop

                if str(
                    obter_configuracao_central_desktop().get(
                        "installation_public_id"
                    )
                    or ""
                ).strip():
                    from core.central.client import CentralClient

                    token_central = CentralClient.from_environment().oauth_token_acesso(
                        self.nome
                    )
                    if token_central:
                        return token_central
            except Exception:
                pass
            try:
                return GerenciadorOAuth().obter_token_acesso(self._oficina_id, "superfrete") or ""
            except Exception:
                pass
        return obter_token(self.nome)

    @requer_licenca_logistica
    def cotar(self, dados: dict[str, Any]) -> list[dict[str, Any]]:
        token, user_agent = self._headers()
        volumes = list(dados.get("volumes") or [])
        payload: dict[str, Any] = {
            "from": {"postal_code": str(dados.get("origem_cep") or "").strip()},
            "to": {"postal_code": str(dados.get("destino_cep") or "").strip()},
            "services": str(dados.get("servicos") or "1,2"),
            "options": {
                "own_hand": bool(dados.get("mao_propria")),
                "receipt": bool(dados.get("aviso_recebimento")),
                "insurance_value": float(dados.get("valor_segurado") or 0),
                "use_insurance_value": bool(dados.get("valor_segurado")),
            },
        }
        if len(volumes) <= 1:
            payload["package"] = _primeiro_volume(volumes)
        else:
            payload["products"] = _produtos(volumes, float(dados.get("valor_segurado") or 0))

        resposta = requisitar_json(
            "POST",
            f"{obter_base_url(self.nome)}/api/v0/calculator",
            token,
            payload,
            user_agent,
            provider=self.nome,
            oficina_id=self._oficina_id or "",
            segura=True,
        )
        if not isinstance(resposta, list):
            raise ErroProvedor("Resposta inesperada da SuperFrete.", payload=resposta)

        cotacoes: list[dict[str, Any]] = []
        for item in resposta:
            if not isinstance(item, dict) or item.get("has_error") or "price" not in item:
                continue
            service_id = int(item.get("id") or 0)
            packages = item.get("packages") or []
            volumes_canonico = []
            for package in packages:
                if not isinstance(package, dict):
                    continue
                dims = package.get("dimensions") or {}
                volumes_canonico.append(
                    {
                        "peso_kg": float(package.get("weight") or 0),
                        "altura_cm": float(dims.get("height") or 0),
                        "largura_cm": float(dims.get("width") or 0),
                        "comprimento_cm": float(dims.get("length") or 0),
                        "tipo_embalagem": str(package.get("format") or ""),
                    }
                )
            cotacoes.append(
                {
                    "provider": self.nome,
                    "provider_quote_id": str(item.get("id") or ""),
                    "service_id": service_id,
                    "service_id_cotado": service_id,
                    "transportadora": str((item.get("company") or {}).get("name") or ""),
                    "servico": str(item.get("name") or _SERVICOS.get(service_id, "")),
                    "valor_cotado": float(item.get("price") or 0),
                    "prazo_dias": int(item.get("delivery_time") or 0),
                    "volumes": volumes_canonico or volumes,
                    "volumes_cotados": list(volumes),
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
        remetente = dict(envio.get("remetente") or {})
        destinatario = dict(envio.get("destinatario") or {})
        service_id = int(cotacao.get("service_id") or 0)
        if service_id <= 0:
            raise ErroProvedorLocal("Cotação sem serviço válido.")

        payload = {
            "from": remetente,
            "to": destinatario,
            "service": service_id,
            "options": {
                "insurance_value": float(envio.get("valor_segurado") or 0) or None,
                "receipt": bool(envio.get("aviso_recebimento")),
                "own_hand": bool(envio.get("mao_propria")),
                "use_insurance_value": bool(envio.get("valor_segurado")),
            },
            "platform": "OficinaPesca",
        }
        if len(volumes) == 1:
            payload["volumes"] = _primeiro_volume(volumes)
        else:
            payload["products"] = _produtos(
                volumes, float(envio.get("valor_segurado") or 0)
            )

        base = obter_base_url(self.nome)
        carrinho = requisitar_json(
            "POST",
            f"{base}/api/v0/cart",
            token,
            payload,
            user_agent,
            provider=self.nome,
            oficina_id=self._oficina_id or "",
            segura=False,
        )
        order_id = str((carrinho or {}).get("id") or "")
        if not order_id:
            raise ErroProvedor("SuperFrete não retornou identificador da etiqueta.", payload=carrinho)

        checkpoint = envio.get("_registrar_checkpoint")

        def registrar_checkpoint(etapa: str) -> None:
            if not callable(checkpoint):
                return
            try:
                checkpoint(
                    etapa,
                    {"provider_operation_id": order_id},
                )
            except Exception as exc:
                raise ErroProvedor(
                    "Não foi possível preservar o checkpoint externo.",
                    payload={"provider_operation_id": order_id},
                ) from exc

        if callable(checkpoint):
            registrar_checkpoint("CARRINHO_CRIADO")
            registrar_checkpoint("CHECKOUT_INICIADO")
        try:
            requisitar_json(
                "POST",
                f"{base}/api/v0/checkout",
                token,
                {"orders": [order_id]},
                user_agent,
                provider=self.nome,
                oficina_id=self._oficina_id or "",
                segura=False,
            )
            if callable(checkpoint):
                registrar_checkpoint("CHECKOUT_CONFIRMADO")
                registrar_checkpoint("IMPRESSAO_INICIADA")
            impressao = requisitar_json(
                "POST",
                f"{base}/api/v0/tag/print",
                token,
                {"orders": [order_id]},
                user_agent,
                provider=self.nome,
                oficina_id=self._oficina_id or "",
                segura=False,
            )
            if callable(checkpoint):
                registrar_checkpoint("IMPRESSAO_CONFIRMADA")
        except Exception as exc:
            payload_erro = (
                dict(exc.payload)
                if isinstance(getattr(exc, "payload", None), dict)
                else {}
            )
            payload_erro["provider_operation_id"] = order_id
            raise ErroProvedor(
                str(exc), payload=payload_erro
            ) from exc
        if callable(checkpoint):
            registrar_checkpoint("CONSULTA_INICIADA")
        try:
            info = requisitar_json(
                "GET",
                f"{base}/api/v0/order/info/{order_id}",
                token,
                user_agent=user_agent,
                provider=self.nome,
                oficina_id=self._oficina_id or "",
            )
        except Exception as exc:
            raise ErroProvedor(
                str(exc), payload={"provider_operation_id": order_id}
            ) from exc
        if not isinstance(info, dict):
            info = {}
        tracking = str(info.get("tracking") or info.get("self_tracking") or "")
        custo_confirmado = _custo_contratacao(info)
        custo_estimado = float(cotacao.get("valor_cotado") or 0)
        return {
            "provider": self.nome,
            "provider_shipment_id": order_id,
            "transportadora": str(cotacao.get("transportadora") or ""),
            "servico": str(cotacao.get("servico") or ""),
            "codigo_rastreio": tracking,
            "tracking_url": str((impressao or {}).get("url") or ""),
            "label_url": str((impressao or {}).get("url") or ""),
            "etiqueta_disponivel": bool(str((impressao or {}).get("url") or "")),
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
                "ORDER_INFO" if custo_confirmado is not None else "COTACAO"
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
            raise ErroProvedor("Envio sem identificador SuperFrete.")
        info = requisitar_json(
            "GET",
            f"{obter_base_url(self.nome)}/api/v0/order/info/{order_id}",
            token,
            user_agent=user_agent,
            provider=self.nome,
            oficina_id=self._oficina_id or "",
        )
        if not isinstance(info, dict):
            info = {}
        eventos = []
        for evento in info.get("events") or []:
            if isinstance(evento, dict):
                eventos.append(
                    {
                        "event_id": str(evento.get("id") or evento.get("code") or ""),
                        "status": str(evento.get("status") or evento.get("description") or ""),
                        "payload": evento,
                    }
                )
        return {
            "provider": self.nome,
            "provider_shipment_id": str(
                info.get("id") or info.get("order_id") or ""
            ),
            "status": str(info.get("status") or envio.get("status_envio") or "").upper(),
            "codigo_rastreio": str(info.get("tracking") or envio.get("codigo_rastreio") or ""),
            "eventos": eventos,
            "raw": info,
        }

    @requer_licenca_logistica
    def cancelar(self, envio: dict[str, Any]) -> dict[str, Any]:
        """Cancelamento externo SuperFrete.

        Endpoint oficial (developers.superfrete.com, ``cancelOrder``):
        ``POST /api/v0/order/cancel`` com ``{"order": {"id", "description"}}``
        e Bearer token da oficina (central OAuth ou token local). Resposta
        200 somente e aceita como confirmacao quando o mapa do pedido traz
        ``canceled: true``; etiquetas postadas/entregues/canceladas retornam
        409. POST inseguro: ``segura=False`` (nunca repetido automaticamente).
        O estorno ao provedor volta para a carteira da conta apos o
        processamento; nenhum valor financeiro local e alterado aqui.
        """
        order_id = str(envio.get("provider_shipment_id") or "").strip()
        if not order_id:
            raise ErroProvedorLocal("Envio sem identificador SuperFrete para cancelar.")
        motivo = str(
            envio.get("motivo_cancelamento") or envio.get("motivo") or ""
        ).strip()
        if not motivo:
            raise ErroProvedorLocal("Motivo do cancelamento e obrigatorio.")
        token, user_agent = self._headers()
        resposta = requisitar_json(
            "POST",
            f"{obter_base_url(self.nome)}/api/v0/order/cancel",
            token,
            {"order": {"id": order_id, "description": motivo}},
            user_agent,
            provider=self.nome,
            oficina_id=self._oficina_id or "",
            segura=False,
        )
        item = resposta.get(order_id) if isinstance(resposta, dict) else None
        if not isinstance(item, dict) or item.get("canceled") is not True:
            raise ErroProvedor(
                "SuperFrete nao confirmou o cancelamento da etiqueta.",
                payload={"codigo": "NAO_CONFIRMADO", "raw": resposta},
            )
        from datetime import datetime, timezone

        return {
            "provider": self.nome,
            "provider_shipment_id": order_id,
            "status": "CANCELADO",
            "canceled": True,
            "cancelado_em": datetime.now(timezone.utc).isoformat(),
            "raw": resposta,
        }