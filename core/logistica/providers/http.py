# -*- coding: utf-8 -*-
"""Cliente HTTP mínimo sem dependências externas.

Política de retry (somente operações seguras):
- GET/HEAD são seguros por padrão; POST somente quando o chamador declara
  ``segura=True`` (cotações e consultas de rastreamento somente leitura).
- Cart/checkout/impressão/cancelamento nunca são repetidos automaticamente:
  timeout ou falha de rede nessas operações propaga para a integração, que
  marca a operação como pendente de conciliação (nunca uma segunda compra).
- 401 com ``oficina_id`` (autenticação central) marca a conexão como inválida
  via ``GerenciadorOAuth.marcar_invalida``; tokens nunca aparecem em
  mensagens ou logs.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import sleep as _dormir
from typing import Any

from config import get_logger

from .base import ErroProvedor

logger = get_logger()

_MAX_TENTATIVAS_SEGURAS = 3
_BACKOFF_BASE_S = 0.5
_BACKOFF_MAX_S = 8.0
_ESPERA_TOTAL_MAX_S = 20.0
_STATUS_RETENTAVEIS = frozenset({429, 500, 502, 503, 504})


def _espera_retry_after(valor: Any) -> float | None:
    """Interpreta Retry-After (segundos ou data HTTP), limitado ao teto."""
    if valor is None:
        return None
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        return max(0.0, min(float(texto), _ESPERA_TOTAL_MAX_S))
    except ValueError:
        pass
    try:
        instante = parsedate_to_datetime(texto)
    except (TypeError, ValueError):
        return None
    if instante is None:
        return None
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=timezone.utc)
    delta = (instante - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, min(delta, _ESPERA_TOTAL_MAX_S))


def _backoff(tentativa: int) -> float:
    return min(_BACKOFF_BASE_S * (2 ** max(tentativa - 1, 0)), _BACKOFF_MAX_S)


def _marcar_401_central(provider: str, oficina_id: str) -> bool:
    """Marca a conexão central como inválida após 401 (sem vazar segredos)."""
    if not provider or not oficina_id:
        return False
    try:
        from infra.central_oauth import GerenciadorOAuth

        return bool(GerenciadorOAuth().marcar_invalida(oficina_id, provider))
    except Exception:
        logger.warning(
            "Falha ao marcar conexão inválida (provider=%s) após HTTP 401.",
            provider,
        )
        return False


def requisitar_json(
    metodo: str,
    url: str,
    token: str,
    payload: dict[str, Any] | None = None,
    user_agent: str = "OficinaPesca (frs.suporte.oficina@gmail.com)",
    timeout: int = 30,
    *,
    provider: str = "",
    oficina_id: str = "",
    segura: bool | None = None,
) -> Any:
    metodo_u = str(metodo or "GET").upper()
    seguro = (metodo_u in {"GET", "HEAD"}) if segura is None else bool(segura)
    max_tentativas = _MAX_TENTATIVAS_SEGURAS if seguro else 1

    corpo = None
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": user_agent,
        "Accept": "application/json",
    }
    if payload is not None:
        corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    tentativa = 0
    espera_total = 0.0
    while True:
        tentativa += 1
        request = urllib.request.Request(
            url, data=corpo, headers=dict(headers), method=metodo_u
        )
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
            status = int(exc.code)
            bruto = exc.read().decode("utf-8", errors="replace")
            try:
                detalhe = json.loads(bruto) if bruto else None
            except ValueError:
                detalhe = bruto
            if status == 401:
                invalidou = _marcar_401_central(str(provider or ""), str(oficina_id or ""))
                mensagem = (
                    "Autenticação inválida no provedor. Reconecte a conta do "
                    "provedor nas configurações de logística."
                )
                if invalidou:
                    mensagem += " A conexão central foi marcada como inválida."
                raise ErroProvedor(mensagem, status=401, payload=detalhe) from exc
            if (
                seguro
                and status in _STATUS_RETENTAVEIS
                and tentativa < max_tentativas
            ):
                cabecalho = getattr(exc, "headers", None)
                espera = _espera_retry_after(
                    cabecalho.get("Retry-After") if cabecalho is not None else None
                )
                if espera is None:
                    espera = _backoff(tentativa)
                if espera_total + espera <= _ESPERA_TOTAL_MAX_S:
                    espera_total += espera
                    logger.info(
                        "HTTP %s no provedor %s (tentativa %s); nova tentativa em %.1fs.",
                        status,
                        provider or "?",
                        tentativa,
                        espera,
                    )
                    _dormir(espera)
                    continue
            mensagem = "Falha na comunicação com o provedor."
            if isinstance(detalhe, dict):
                mensagem = str(
                    detalhe.get("message")
                    or detalhe.get("error")
                    or detalhe.get("mensagem")
                    or mensagem
                )
            raise ErroProvedor(mensagem, status=status, payload=detalhe) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if seguro and tentativa < max_tentativas:
                espera = _backoff(tentativa)
                if espera_total + espera <= _ESPERA_TOTAL_MAX_S:
                    espera_total += espera
                    logger.info(
                        "Falha de rede com o provedor %s (tentativa %s); repetindo.",
                        provider or "?",
                        tentativa,
                    )
                    _dormir(espera)
                    continue
            raise ErroProvedor(f"Falha de rede com o provedor: {exc}") from exc
