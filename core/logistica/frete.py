# -*- coding: utf-8 -*-
"""Orquestração de frete, contratação e rastreamento."""

from __future__ import annotations

from typing import Any

from core.logistica.acesso import licenca_logistica_validada
from core.logistica.providers.base import ErroProvedor, obter_provedor
from core.logistica.repository import criar_envio
from core.logistica.service import normalizar_volumes


MODALIDADES = ("RETIRADA", "ENTREGA_PROPRIA", "TRANSPORTADORA")


def calcular_resultado(
    valor_cotado: float, valor_cobrado_cliente: float, custo_real: float | None = None
) -> float:
    cotado = float(valor_cotado or 0)
    cobrado = float(valor_cobrado_cliente or 0)
    custo = float(custo_real if custo_real is not None else cotado)
    return cobrado - custo


def validar_dados_cotacao(dados: dict[str, Any]) -> tuple[bool, str]:
    if not str(dados.get("origem_cep") or "").strip():
        return False, "CEP de origem é obrigatório."
    if not str(dados.get("destino_cep") or "").strip():
        return False, "CEP de destino é obrigatório."
    try:
        normalizar_volumes(dados.get("volumes"))
    except ValueError as exc:
        return False, str(exc)
    return True, ""


# Provedores efetivamente cotados para o cliente. SuperFrete é o único
# provedor de frete apresentado aos clientes. Melhor Envio permanece
# preservado internamente e pode ser usado explicitamente via
# "provedores": ["melhor_envio"] para eventual reativação futura.
PROVEDORES_CLIENTE = ("superfrete",)


def cotar_fretes(dados: dict[str, Any]) -> list[dict[str, Any]]:
    with licenca_logistica_validada():
        ok, mensagem = validar_dados_cotacao(dados)
        if not ok:
            raise ErroProvedor(mensagem)
        provedores = dados.get("provedores") or list(PROVEDORES_CLIENTE)
        oficina_id = str(dados.get("oficina_id") or "").strip() or None
        resultado: list[dict[str, Any]] = []
        erros: list[dict[str, Any]] = []
        for provider in provedores:
            try:
                resultado.extend(
                    obter_provedor(str(provider), oficina_id=oficina_id).cotar(dados)
                )
            except ErroProvedor as exc:
                erros.append({"provider": str(provider), "erro": exc.mensagem})
        if not resultado:
            detalhe = "; ".join(f"{e['provider']}: {e['erro']}" for e in erros)
            raise ErroProvedor(detalhe or "Nenhum serviço disponível para a cotação.")
        return resultado


def cotar_frete(dados: dict[str, Any]) -> dict[str, Any]:
    return cotar_fretes(dados)[0]


def criar_etiqueta(envio: dict[str, Any]) -> dict[str, Any]:
    with licenca_logistica_validada():
        provider = str(envio.get("provider") or "").strip().lower()
        if not provider:
            raise ErroProvedor("Provider é obrigatório para contratar etiqueta.")
        oficina_id = str(envio.get("oficina_id") or "").strip() or None
        return obter_provedor(provider, oficina_id=oficina_id).criar_etiqueta(envio)


def rastrear_envio(envio: dict[str, Any]) -> dict[str, Any]:
    with licenca_logistica_validada():
        provider = str(envio.get("provider") or "").strip().lower()
        if not provider:
            raise ErroProvedor("Provider é obrigatório para rastrear envio.")
        oficina_id = str(envio.get("oficina_id") or "").strip() or None
        return obter_provedor(provider, oficina_id=oficina_id).rastrear(envio)


def persistir_envio(
    envio: dict[str, Any], source_type: str, source_id: int | None, os_id: int | None = None
) -> int:
    dados = dict(envio or {})
    dados.update(
        {
            "source_type": str(source_type or "").strip().upper(),
            "source_id": int(source_id) if source_id not in (None, "") else None,
            "os_id": int(os_id) if os_id not in (None, "") else None,
            "valor_frete": float(dados.get("valor_cobrado_cliente") or 0),
        }
    )
    return criar_envio(dados)


def cancelar_envio(envio: dict[str, Any]) -> dict[str, Any]:
    """Solicita cancelamento do envio junto ao provedor.

    Delegue para ``ProvedorBase.cancelar``. Quando o provedor não suporta
    cancelamento externo, levanta ``ErroProvedorLocal`` e o chamador deve
    usar apenas cancelamento local (banco).
    """
    with licenca_logistica_validada():
        provider = str(envio.get("provider") or "").strip().lower()
        if not provider:
            raise ErroProvedor("Provider é obrigatório para cancelar envio.")
        oficina_id = str(envio.get("oficina_id") or "").strip() or None
        return obter_provedor(provider, oficina_id=oficina_id).cancelar(envio)