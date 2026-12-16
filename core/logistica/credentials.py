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


def resolver_oficina_id() -> str:
    """Identificador REAL da oficina/instalação (nunca ID de O.S./venda).

    Fontes, em ordem: variável ``OFP_OFICINA_ID``; ``[logistica] oficina_id``
    do config.cfg; ``[central] identificador_publico`` (installation_public_id
    provisionado pela Central). Vazio quando nenhuma está configurada.
    """
    valor_env = str(os.environ.get("OFP_OFICINA_ID", "") or "").strip()
    if valor_env:
        return valor_env
    valor_cfg = _valor_cfg("logistica", "oficina_id")
    if valor_cfg:
        return valor_cfg
    return _valor_cfg("central", "identificador_publico")


def _escopo_efetivo(oficina_id: str = "") -> str:
    return str(oficina_id or "").strip() or resolver_oficina_id() or "local"


def obter_token(
    provider: str, ambiente: str | None = None, oficina_id: str = ""
) -> str:
    provider_norm = str(provider or "").strip().lower()
    nomes = _NOMES_TOKEN.get(provider_norm)
    if not nomes:
        return ""
    ambiente_v = str(ambiente or "").strip().lower() or obter_ambiente(provider_norm)
    try:
        from core.logistica import cofre

        token_cofre = cofre.obter_token(
            provider_norm, ambiente_v, _escopo_efetivo(oficina_id)
        )
        if token_cofre:
            return token_cofre
    except Exception:
        pass
    env_nome, cfg_nome = nomes
    return str(os.environ.get(env_nome, "") or _valor_cfg("logistica", cfg_nome)).strip()


def salvar_token_local(provider: str, token: str, ambiente: str | None = None) -> None:
    """Salva a chave local no cofre DPAPI (ambiente/escopo atuais)."""
    from core.logistica import cofre

    provider_norm = str(provider or "").strip().lower()
    ambiente_v = str(ambiente or "").strip().lower() or obter_ambiente(provider_norm)
    cofre.salvar_token(provider_norm, ambiente_v, _escopo_efetivo(), token)


def apagar_token_local(provider: str, ambiente: str | None = None) -> bool:
    """Remove a chave local salva no cofre (ambiente/escopo atuais)."""
    from core.logistica import cofre

    provider_norm = str(provider or "").strip().lower()
    ambiente_v = str(ambiente or "").strip().lower() or obter_ambiente(provider_norm)
    return cofre.apagar_token(provider_norm, ambiente_v, _escopo_efetivo())


def credencial_local_salva(provider: str, ambiente: str | None = None) -> bool:
    """True quando existe chave local protegida no cofre para o ambiente."""
    try:
        from core.logistica import cofre

        provider_norm = str(provider or "").strip().lower()
        ambiente_v = str(ambiente or "").strip().lower() or obter_ambiente(provider_norm)
        return cofre.credencial_salva(provider_norm, ambiente_v, _escopo_efetivo())
    except Exception:
        return False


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
    if ambiente in {"sandbox", "homolog", "homologacao", "homologação"}:
        return "sandbox"
    raise ValueError(
        f"Ambiente invalido para {provider_norm}: {ambiente!r}. "
        "Use sandbox, homolog, homologacao, prod, production ou producao."
    )


def salvar_ambiente(provider: str, ambiente: str) -> None:
    """Persiste o ambiente do provedor em ``[logistica]`` do config.cfg."""
    provider_norm = str(provider or "").strip().lower()
    nomes = _NOMES_AMBIENTE.get(provider_norm)
    if not nomes:
        raise ValueError(f"Provedor sem ambiente configurável: {provider_norm}")
    ambiente_v = str(ambiente or "").strip().lower()
    if ambiente_v in {"prod", "production", "producao"}:
        ambiente_v = "producao"
    elif ambiente_v in {"homolog", "homologacao"}:
        ambiente_v = "homologacao"
    elif ambiente_v != "sandbox":
        raise ValueError("Ambiente inválido (use sandbox ou producao).")
    _env_nome, cfg_nome = nomes
    cfg = _cfg()
    if not cfg.has_section("logistica"):
        cfg.add_section("logistica")
    cfg.set("logistica", cfg_nome, ambiente_v)
    cfg_path = os.path.join(config.DIRETORIO_ATUAL, "config.cfg")
    with open(cfg_path, "w", encoding="utf-8") as f:
        cfg.write(f)
    try:
        config._CFG = cfg
    except Exception:
        pass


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


def credencial_disponivel(
    provider: str, ambiente: str | None = None, oficina_id: str = ""
) -> bool:
    return bool(obter_token(provider, ambiente=ambiente, oficina_id=oficina_id))
