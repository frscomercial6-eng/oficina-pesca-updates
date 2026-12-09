# -*- coding: utf-8 -*-
"""Leitura de credenciais logísticas fora do banco versionado."""

from __future__ import annotations

import os
from typing import Any

import config


_AMBIENTES = {
    "superfrete": {
        "sandbox": "https://sandbox.superfrete.com",
        "producao": "https://api.superfrete.com",
    },
    "melhor_envio": {
        "sandbox": "https://sandbox.melhorenvio.com.br",
        "producao": "https://melhorenvio.com.br",
    },
    "correios": {
        "homologacao": "https://apihom.correios.com.br/srorastro",
        "producao": "https://apigw.correios.com.br/srorastro",
    },
}

_NOMES_AMBIENTE = {
    "superfrete": ("OFP_SUPERFRETE_AMBIENTE", "superfrete_ambiente"),
    "melhor_envio": ("OFP_MELHOR_ENVIO_AMBIENTE", "melhor_envio_ambiente"),
    "correios": ("OFP_CORREIOS_AMBIENTE", "correios_ambiente"),
}

_NOMES_TOKEN = {
    "superfrete": ("OFP_SUPERFRETE_TOKEN", "superfrete_token"),
    "melhor_envio": ("OFP_MELHOR_ENVIO_TOKEN", "melhor_envio_token"),
    "correios": ("OFP_CORREIOS_TOKEN", "correios_token"),
}


def _cfg() -> Any:
    try:
        return config._ler_cfg()
    except Exception:
        return config._CFG


def _valor_cfg(secao: str, chave: str) -> str:
    cfg = _cfg()
    try:
        return str(cfg.get(secao, chave, fallback="") or "").strip()
    except Exception:
        return ""


def obter_token(provider: str) -> str:
    provider_norm = str(provider or "").strip().lower()
    nomes = _NOMES_TOKEN.get(provider_norm)
    if not nomes:
        return ""
    env_nome, cfg_nome = nomes
    return str(os.environ.get(env_nome, "") or _valor_cfg("logistica", cfg_nome)).strip()


def obter_ambiente(provider: str) -> str:
    provider_norm = str(provider or "").strip().lower()
    nomes = _NOMES_AMBIENTE.get(provider_norm)
    if not nomes:
        return "sandbox"
    env_nome, cfg_nome = nomes
    ambiente = str(
        os.environ.get(env_nome, "") or _valor_cfg("logistica", cfg_nome) or "sandbox"
    ).strip().lower()
    if ambiente in {"prod", "production", "producao"}:
        return "producao"
    if ambiente in {"homolog", "homologacao"}:
        return "homologacao"
    return ambiente or "sandbox"


def obter_base_url(provider: str) -> str:
    provider_norm = str(provider or "").strip().lower()
    ambiente = obter_ambiente(provider_norm)
    return _AMBIENTES.get(provider_norm, {}).get(ambiente, "")


def obter_user_agent() -> str:
    return str(
        os.environ.get("OFP_LOGISTICA_USER_AGENT", "")
        or _valor_cfg("logistica", "user_agent")
        or "OficinaPesca (frs.suporte.oficina@gmail.com)"
    ).strip()


def credencial_disponivel(provider: str) -> bool:
    return bool(obter_token(provider))