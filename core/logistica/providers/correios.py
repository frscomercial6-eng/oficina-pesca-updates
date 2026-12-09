# -*- coding: utf-8 -*-
"""Adapter Correios: rastreamento SRO Rastro v3, sem contratação."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from ..credentials import obter_base_url, obter_token, obter_user_agent
from .base import ErroProvedor, ProvedorBase, requer_licenca_logistica
from .http import requisitar_json


class CorreiosProvedor(ProvedorBase):
    nome = "correios"

    def __init__(self, oficina_id: str | None = None) -> None:
        self._oficina_id = oficina_id

    @requer_licenca_logistica
    def cotar(self, dados: dict[str, Any]) -> list[dict[str, Any]]:
        raise ErroProvedor(
            "Correios não contrata frete por esta integração; use SuperFrete ou Melhor Envio."
        )

    @requer_licenca_logistica
    def criar_etiqueta(self, envio: dict[str, Any]) -> dict[str, Any]:
        raise ErroProvedor(
            "Correios não emite etiqueta por esta integração; registre o envio manualmente."
        )

    @requer_licenca_logistica
    def rastrear(self, envio: dict[str, Any]) -> dict[str, Any]:
        token = obter_token(self.nome)
        codigo = str(envio.get("codigo_rastreio") or "").strip()
        if not codigo:
            raise ErroProvedor("Envio Correios sem código de rastreio.")
        if not token:
            return {
                "status": str(envio.get("status_envio") or "").upper(),
                "codigo_rastreio": codigo,
                "eventos": [],
                "manual": True,
                "raw": {},
            }

        resposta = requisitar_json(
            "GET",
            f"{obter_base_url(self.nome)}/v1/objetos/{quote(codigo)}?resultado=T",
            token,
            user_agent=obter_user_agent(),
        )
        objetos = (resposta or {}).get("objetos") if isinstance(resposta, dict) else None
        objeto = objetos[0] if isinstance(objetos, list) and objetos else {}
        if not isinstance(objeto, dict):
            objeto = {}
        eventos = []
        for evento in objeto.get("eventos") or []:
            if not isinstance(evento, dict):
                continue
            eventos.append(
                {
                    "event_id": str(evento.get("codigo") or evento.get("dtHrCriado") or ""),
                    "status": str(evento.get("descricao") or evento.get("tipo") or ""),
                    "payload": evento,
                }
            )
        return {
            "status": str(envio.get("status_envio") or "").upper(),
            "codigo_rastreio": codigo,
            "eventos": eventos,
            "raw": resposta,
        }