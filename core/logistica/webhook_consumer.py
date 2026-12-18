# -*- coding: utf-8 -*-
"""Consumidor de eventos logísticos enfileirados pelo FRS Central.

O consumidor opera em ciclo: claim -> processar localmente (idempotente) ->
ack somente após persistência local confirmada. Eventos não processados
permanecem na fila para retentativa posterior.

Não modifica Supabase remotamente; apenas consome a API Central da oficina
(claim/ack) e persiste localmente no SQLite.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

import config
from config import get_logger
from core.logistica.acesso import exigir_licenca_logistica, logistica_liberada
from core.logistica.providers.base import ErroProvedor, ErroProvedorLocal
from core.logistica.repository import (
    listar_eventos,
    registrar_evento,
    vincular_evento_por_operacao,
)

logger = get_logger()


class WebhookConsumerError(RuntimeError):
    """Erro geral do consumidor de webhooks."""


class WebhookConsumerAuthError(WebhookConsumerError):
    """Falha de autenticação com a API Central."""


class WebhookConsumer:
    """Consome eventos logísticos da fila central e os persiste localmente."""

    def __init__(
        self,
        oficina_id: str,
        instalacao_id: str,
        base_url: str | None = None,
        bearer_token: str | None = None,
    ) -> None:
        self.oficina_id = str(oficina_id or "").strip()
        self.instalacao_id = str(instalacao_id or "").strip()
        self.base_url = str(
            base_url
            or os.environ.get("FRS_CENTRAL_API_URL", "")
        ).strip().rstrip("/")
        self.bearer_token = str(bearer_token or "").strip()
        if not self.oficina_id:
            raise WebhookConsumerError("oficina_id é obrigatório.")
        if not self.instalacao_id:
            raise WebhookConsumerError("instalacao_id é obrigatório.")
        if not self.base_url:
            raise WebhookConsumerError("base_url da API Central é obrigatório.")
        if not self.bearer_token:
            raise WebhookConsumerError("bearer_token é obrigatório.")

    # ------------------------------------------------------------------
    #  Requisições HTTP à API Central
    # ------------------------------------------------------------------

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.bearer_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    def _post_json(self, caminho: str, payload: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}{caminho}"
        corpo = None
        headers = self._headers()
        if payload is not None:
            corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        requisicao = urllib.request.Request(
            url, data=corpo, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(requisicao, timeout=30) as resposta:
                bruto = resposta.read().decode("utf-8", errors="replace")
                if not bruto:
                    return {}
                try:
                    return json.loads(bruto)
                except ValueError:
                    return bruto
        except urllib.error.HTTPError as exc:
            bruto = exc.read().decode("utf-8", errors="replace")
            if exc.code == 401 or exc.code == 403:
                raise WebhookConsumerAuthError(
                    f"Autenticação rejeitada pela API Central ({exc.code})."
                ) from exc
            raise WebhookConsumerError(
                f"Falha na API Central ({exc.code}): {bruto[:200]}"
            ) from exc
        except urllib.error.URLError as exc:
            raise WebhookConsumerError(
                f"Falha de rede ao contatar a API Central: {exc.reason}"
            ) from exc

    def claim_evento(self) -> dict[str, Any] | None:
        """Reclama o próximo evento pendente da fila central.

        Retorna ``None`` quando não há eventos disponíveis.
        """
        resposta = self._post_json(
            "/desktop/logistica/claim",
            {
                "oficina_id": self.oficina_id,
                "instalacao_id": self.instalacao_id,
            },
        )
        if not isinstance(resposta, dict):
            return None
        item = resposta.get("item")
        if not isinstance(item, dict):
            return None
        return item

    def ack_evento(
        self,
        evento_id: str,
        claim_id: str,
        fencing_version: int,
        resultado: dict[str, Any] | None = None,
    ) -> None:
        """Confirma o processamento do evento junto à API Central.

        Somente chamado após persistência local bem-sucedida.
        """
        payload: dict[str, Any] = {
            "claim_id": claim_id,
            "fencing_version": int(fencing_version),
        }
        if resultado is not None:
            payload["resultado"] = resultado
        self._post_json(
            f"/desktop/logistica/{evento_id}/ack",
            payload,
        )

    # ------------------------------------------------------------------
    #  Processamento local de eventos
    # ------------------------------------------------------------------

    def _mapear_status_externo(
        self, provider: str, event_type: str, payload: dict[str, Any]
    ) -> str:
        """Mapeia um evento externo para um status interno de envio.

        O mapeamento é conservador: eventos desconhecidos resultam em
        string vazia, preservando o status atual do envio.
        """
        tipo = str(event_type or "").strip().upper()
        dados = payload.get("data") if isinstance(payload, dict) else {}
        status_bruto = (
            dados.get("status")
            or dados.get("status_envio")
            or str(payload.get("status") or "")
        )
        status = str(status_bruto or "").strip().upper()

        mapa = {
            "CONTRATADO": "CONTRATADO",
            "ETIQUETA_GERADA": "ETIQUETA_GERADA",
            "POSTADO": "POSTADO",
            "EM_TRANSITO": "EM_TRANSITO",
            "ENTREGUE": "ENTREGUE",
            "CANCELADO": "CANCELADO",
            "ERRO": "ERRO",
            "PAGO": "CONTRATADO",
            "PAID": "CONTRATADO",
            "POSTED": "POSTADO",
            "IN_TRANSIT": "EM_TRANSITO",
            "DELIVERED": "ENTREGUE",
            "GENERATED": "ETIQUETA_GERADA",
            "READY": "CONTRATADO",
            "STATUS": "",
        }
        return mapa.get(status, "")

    def _extrair_ids_evento(
        self, item: dict[str, Any]
    ) -> tuple[str, str, str | None, str, dict[str, Any]]:
        """Extrai IDs e payload do item de evento reclamado.

        Retorna (evento_id, provider, provider_operation_id, event_type, payload).
        """
        evento_id = str(item.get("id") or item.get("evento_id") or "")
        provider = str(item.get("provider") or "").strip().lower()
        provider_operation_id = str(
            item.get("provider_operation_id") or ""
        ) or None
        event_type = str(item.get("tipo") or item.get("event_type") or "")
        payload_raw = item.get("payload")
        if isinstance(payload_raw, str):
            try:
                payload = json.loads(payload_raw)
            except ValueError:
                payload = {"raw": payload_raw}
        elif isinstance(payload_raw, dict):
            payload = dict(payload_raw)
        else:
            payload = {}
        if not evento_id:
            raise WebhookConsumerError("Evento sem ID identificável.")
        if not provider:
            raise WebhookConsumerError("Evento sem provider.")
        return evento_id, provider, provider_operation_id, event_type, payload

    def processar_evento(self, item: dict[str, Any]) -> dict[str, Any]:
        """Processa um evento reclamado: persiste localmente e retorna resultado.

        Idempotente: eventos duplicados (mesmo provider + event_id) são
        detectados pelo banco e ignorados na persistência.

        Não levanta exceção para duplicidade (é comportamento esperado).
        Levanta WebhookConsumerError apenas para falhas reais de persistência.
        """
        (
            evento_id,
            provider,
            provider_operation_id,
            event_type,
            payload,
        ) = self._extrair_ids_evento(item)

        status = self._mapear_status_externo(provider, event_type, payload)
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)

        # 1. Registra o evento (idempotente).
        criado = registrar_evento(
            provider=provider,
            event_id=evento_id,
            status=status,
            payload_json=payload_json,
            processado=0,
        )

        # 2. Vincula o evento ao envio quando há provider_operation_id,
        # preservando a conciliação para eventos ainda sem envio correspondente.
        if provider_operation_id:
            vincular_evento_por_operacao(
                provider,
                provider_operation_id,
                evento_id,
            )
            logger.info(
                "Evento %s vinculado a provider_operation_id=%s.",
                evento_id,
                provider_operation_id,
            )

        return {
            "evento_id": evento_id,
            "provider": provider,
            "provider_operation_id": provider_operation_id,
            "event_type": event_type,
            "status": status,
            "criado": bool(criado),
            "duplicado": not bool(criado),
        }

    # ------------------------------------------------------------------
    #  Ciclo principal
    # ------------------------------------------------------------------

    def processar_um(self) -> dict[str, Any] | None:
        """Reclama, processa e ack de um único evento.

        Retorna None quando não há eventos na fila.
        O ack é feito SOMENTE após persistência local bem-sucedida.
        Se o processamento falhar, o evento não é ackado e permanece na fila.
        """
        exigir_licenca_logistica()

        item = self.claim_evento()
        if item is None:
            return None

        evento_id = str(item.get("id") or item.get("evento_id") or "")
        claim_id = str(item.get("claim_id") or "")
        fencing_version = int(item.get("fencing_version") or 0)

        try:
            resultado = self.processar_evento(item)
        except Exception as exc:
            # Não acka: evento permanece na fila para nova tentativa.
            logger.error(
                "Falha ao processar evento %s: %s", evento_id, exc
            )
            raise WebhookConsumerError(
                f"Falha ao processar evento {evento_id}: {exc}"
            ) from exc

        # ACK somente após persistência local confirmada.
        try:
            self.ack_evento(
                evento_id=evento_id,
                claim_id=claim_id,
                fencing_version=fencing_version,
                resultado=resultado,
            )
        except Exception as exc:
            # Persistiu localmente mas falhou no ack. O evento pode ser
            # reprocessado (idempotente), mas não será perdido.
            logger.warning(
                "Evento %s persistido localmente mas falhou no ACK: %s",
                evento_id,
                exc,
            )
            raise WebhookConsumerError(
                f"Evento {evento_id} processado localmente mas ACK falhou: {exc}"
            ) from exc

        return resultado

    def processar_todos(self, limite: int = 50) -> list[dict[str, Any]]:
        """Processa eventos da fila até esgotar ou atingir o limite.

        Retorna a lista de resultados. Falhas individuais não interrompem
        o lote: eventos com erro são registrados e o loop continua.
        """
        resultados: list[dict[str, Any]] = []
        for _ in range(limite):
            try:
                resultado = self.processar_um()
            except WebhookConsumerError as exc:
                resultados.append({"erro": str(exc)})
                continue
            if resultado is None:
                break
            resultados.append(resultado)
        return resultados

    def listar_pendentes_locais(
        self, processado: int = 0
    ) -> list[dict[str, Any]]:
        """Lista eventos locais pendentes de processamento (diagnóstico)."""
        return listar_eventos(processado=processado)

    def esta_autorizado(self) -> bool:
        """Verifica se a licença libera o módulo logística."""
        return logistica_liberada()


def criar_consumidor(
    oficina_id: str,
    instalacao_id: str,
    base_url: str | None = None,
    bearer_token: str | None = None,
) -> WebhookConsumer:
    """Factory para criar um WebhookConsumer validado."""
    if not logistica_liberada():
        from core.logistica.acesso import LicencaLogisticaInativa

        raise LicencaLogisticaInativa()
    return WebhookConsumer(
        oficina_id=oficina_id,
        instalacao_id=instalacao_id,
        base_url=base_url,
        bearer_token=bearer_token,
    )
