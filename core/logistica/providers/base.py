# -*- coding: utf-8 -*-
"""Contrato comum dos provedores de frete."""

from __future__ import annotations

from functools import wraps
from typing import Any

from core.logistica.acesso import exigir_licenca_logistica


def requer_licenca_logistica(func):
    """Valida a licença exatamente no ponto anterior à operação externa."""
    @wraps(func)
    def protegido(*args, **kwargs):
        exigir_licenca_logistica()
        return func(*args, **kwargs)

    return protegido


class ErroProvedor(RuntimeError):
    def __init__(self, mensagem: str, status: int | None = None, payload: Any = None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status = status
        self.payload = payload


class ErroProvedorLocal(ErroProvedor):
    """Falha validada antes de produzir qualquer efeito externo."""


class ProvedorBase:
    nome = ""

    def cotar(self, dados: dict[str, Any]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def criar_etiqueta(self, envio: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def rastrear(self, envio: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def cancelar(self, envio: dict[str, Any]) -> dict[str, Any]:
        """Solicita cancelamento do envio junto ao provedor.

        Retorna dict com ``provider``, ``provider_shipment_id``, ``status``
        e ``cancelado_em`` quando o provedor suporta cancelamento externo.
        Levanta ``ErroProvedorLocal`` quando o provedor não suporta a
        operação (apenas cancelamento local está disponível).
        """
        raise ErroProvedorLocal(
            f"Provedor {self.nome!r} não suporta cancelamento externo."
        )


def obter_provedor(provider: str, oficina_id: str | None = None) -> ProvedorBase:
    from .correios import CorreiosProvedor
    from .melhor_envio import MelhorEnvioProvedor
    from .superfrete import SuperFreteProvedor

    normalizado = str(provider or "").strip().lower()
    mapa = {
        "superfrete": SuperFreteProvedor,
        "melhor_envio": MelhorEnvioProvedor,
        "correios": CorreiosProvedor,
    }
    if normalizado not in mapa:
        raise ErroProvedor(f"Provedor não suportado: {provider!r}.")
    return mapa[normalizado](oficina_id=oficina_id)