# -*- coding: utf-8 -*-
"""Cliente HTTP mínimo sem dependências externas."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .base import ErroProvedor


def requisitar_json(
    metodo: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
    user_agent: str = "OficinaPesca (frs.suporte.oficina@gmail.com)",
    timeout: int = 30,
) -> Any:
    corpo = None
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": user_agent,
        "Accept": "application/json",
    }
    if payload is not None:
        corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url, data=corpo, headers=headers, method=metodo.upper())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resposta:
            bruto = resposta.read().decode("utf-8", errors="replace")
            if not bruto:
                return {}
            try:
                return json.loads(bruto)
            except ValueError:
                return bruto
    except urllib.error.HTTPError as exc:
        bruto = exc.read().decode("utf-8", errors="replace")
        try:
            detalhe = json.loads(bruto) if bruto else None
        except ValueError:
            detalhe = bruto
        mensagem = "Falha na comunicação com o provedor."
        if isinstance(detalhe, dict):
            mensagem = str(
                detalhe.get("message")
                or detalhe.get("error")
                or detalhe.get("mensagem")
                or mensagem
            )
        raise ErroProvedor(mensagem, status=int(exc.code), payload=detalhe) from exc
    except urllib.error.URLError as exc:
        raise ErroProvedor(f"Falha de rede com o provedor: {exc.reason}") from exc