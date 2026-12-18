from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from datetime import datetime
from typing import Any, Callable

import config
from core.central.client import CentralClient, CentralClientError
from core.logistica.acesso import exigir_licenca_logistica
from core.logistica.repository import (
    atualizar_status_envio,
    registrar_evento,
    vincular_evento_envio,
)
from core.os_repository import (
    obter_proximo_numero_orcamento_oficial,
    salvar_orcamento_aguardo_oficial,
)
from core.os_service import montar_payload_os


LOGGER = logging.getLogger("frs.central.desktop")
_WORKER: "CentralDesktopWorker | None" = None


class CentralDesktopWorker:
    def __init__(
        self,
        client: CentralClient,
        *,
        poll_interval: int = 120,
    ) -> None:
        self.client = client
        self.poll_interval = max(60, min(int(poll_interval), 900))
        self._stop_event = threading.Event()

    def run_once(self) -> dict[str, int]:
        processed = {"apk": 0, "logistica": 0}
        request = self.client.claim_apk_request()
        if request:
            result = self._process_apk_request(request)
            self.client.ack_apk_request(
                str(request["id"]),
                os_id=int(result["os_id"]),
                claim_id=str(request["claim_id"]),
                fencing_version=int(request["fencing_version"]),
            )
            self._mark_apk_acked(str(request["id"]))
            processed["apk"] = 1

        event = self.client.claim_logistics_event()
        if event:
            self._process_logistics_event(event)
            self.client.ack_logistics_event(
                str(event["id"]),
                claim_id=str(event["claim_id"]),
                fencing_version=int(event["fencing_version"]),
            )
            self._mark_logistics_acked(str(event["id"]))
            processed["logistica"] = 1
        return processed

    def run_forever(self) -> None:
        backoff = self.poll_interval
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                config.sincronizar_email_oficina_central(
                    central_client=self.client
                )
                self.run_once()
                backoff = self.poll_interval
            except CentralClientError as exc:
                LOGGER.warning("Central indisponível; Desktop segue offline.")
                backoff = (
                    self.poll_interval
                    if not exc.retryable
                    else min(max(backoff * 2, self.poll_interval), 900)
                )
            except Exception as exc:
                LOGGER.exception(
                    "Falha no processamento central; nova tentativa adiada."
                )
                backoff = min(max(backoff * 2, self.poll_interval), 900)
            elapsed = time.monotonic() - started
            delay = max(5.0, backoff - elapsed)
            self._stop_event.wait(delay * random.uniform(0.8, 1.2))

    def stop(self) -> None:
        self._stop_event.set()

    def _process_apk_request(self, request: dict[str, Any]) -> dict[str, Any]:
        request_id = str(request.get("id") or "").strip()
        payload = request.get("payload")
        if not request_id or not isinstance(payload, dict):
            raise ValueError("Solicitação APK inválida.")

        with config.get_db_connection() as conn:
            cursor = conn.cursor()
            self._ensure_local_tables(cursor)
            existing = cursor.execute(
                "SELECT os_id FROM central_apk_resultados WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if existing:
                return {"os_id": int(existing[0])}

            cursor.execute("BEGIN IMMEDIATE")
            existing = cursor.execute(
                "SELECT os_id FROM central_apk_resultados WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if existing:
                conn.commit()
                return {"os_id": int(existing[0])}

            os_id = obter_proximo_numero_orcamento_oficial(cursor)
            cliente = payload.get("cliente")
            equipamentos = payload.get("equipamentos")
            if not isinstance(cliente, dict) or not isinstance(equipamentos, list):
                raise ValueError("Solicitação APK sem cliente/equipamentos.")
            normalized_equipment = []
            for item in equipamentos:
                if not isinstance(item, dict):
                    raise ValueError("Equipamento APK inválido.")
                normalized_equipment.append(
                    {
                        "equipamento": str(item.get("equipamento") or "").strip(),
                        "defeito": str(item.get("defeito") or "").strip(),
                        "itens": list(item.get("itens") or []),
                        "opcional": float(item.get("opcional") or 0),
                        "frete": float(item.get("frete") or 0),
                        "desconto": float(item.get("desconto") or 0),
                        "prazo": str(item.get("prazo") or "7 dias úteis"),
                        "obs": str(item.get("obs") or ""),
                    }
                )
            dados = montar_payload_os(
                os_id=os_id,
                cliente=str(cliente.get("nome") or ""),
                telefone=str(cliente.get("telefone") or ""),
                endereco=str(cliente.get("endereco") or ""),
                equipamentos=normalized_equipment,
                status="AGUARDANDO",
            )
            salvar_orcamento_aguardo_oficial(
                os_id,
                dados,
                cursor=cursor,
            )
            cursor.execute(
                """
                INSERT INTO central_apk_resultados (
                    request_id, os_id, processado_em, ack_em
                ) VALUES (?, ?, ?, NULL)
                """,
                (request_id, os_id, datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
            return {"os_id": os_id}

    def _process_logistics_event(self, event: dict[str, Any]) -> None:
        exigir_licenca_logistica()
        event_id = str(event.get("id") or "").strip()
        payload = event.get("payload")
        provider = str(event.get("provider") or "").strip().lower()
        provider_event_id = str(
            event.get("provider_event_id") or ""
        ).strip()
        if not event_id or not provider or not provider_event_id:
            raise ValueError("Evento logístico central inválido.")
        with config.get_db_connection() as conn:
            cursor = conn.cursor()
            self._ensure_local_tables(cursor)
            existing = cursor.execute(
                "SELECT 1 FROM central_logistica_resultados WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if existing:
                return
            cursor.execute("BEGIN IMMEDIATE")
            registrar_evento(
                provider,
                provider_event_id,
                str(event.get("tipo") or ""),
                json.dumps(payload or {}, ensure_ascii=False),
                conn=conn,
                processado=1,
            )
            provider_operation_id = str(
                event.get("provider_operation_id") or ""
            ).strip()
            if provider_operation_id:
                cursor.execute(
                    """
                    SELECT id
                    FROM envios
                    WHERE LOWER(TRIM(provider)) = ?
                      AND provider_shipment_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (provider, provider_operation_id),
                )
                row = cursor.fetchone()
                if row:
                    vincular_evento_envio(
                        provider,
                        provider_event_id,
                        int(row[0]),
                        conn=conn,
                    )
                    atualizar_status_envio(
                        int(row[0]),
                        str(event.get("tipo") or "").strip(),
                        conn=conn,
                    )
            cursor.execute(
                """
                INSERT INTO central_logistica_resultados (
                    event_id, provider, provider_event_id, processado_em, ack_em
                ) VALUES (?, ?, ?, ?, NULL)
                """,
                (
                    event_id,
                    provider,
                    provider_event_id,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()

    def _mark_apk_acked(self, request_id: str) -> None:
        with config.get_db_connection() as conn:
            conn.execute(
                "UPDATE central_apk_resultados SET ack_em = ? WHERE request_id = ?",
                (datetime.now().isoformat(timespec="seconds"), request_id),
            )
            conn.commit()

    def _mark_logistics_acked(self, event_id: str) -> None:
        with config.get_db_connection() as conn:
            conn.execute(
                "UPDATE central_logistica_resultados SET ack_em = ? WHERE event_id = ?",
                (datetime.now().isoformat(timespec="seconds"), event_id),
            )
            conn.commit()

    @staticmethod
    def _ensure_local_tables(cursor) -> None:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS central_apk_resultados (
                request_id TEXT PRIMARY KEY,
                os_id INTEGER NOT NULL,
                processado_em TEXT NOT NULL,
                ack_em TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS central_logistica_resultados (
                event_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                provider_event_id TEXT NOT NULL,
                processado_em TEXT NOT NULL,
                ack_em TEXT,
                UNIQUE(provider, provider_event_id)
            )
            """
        )


def start_desktop_worker_if_configured() -> CentralDesktopWorker | None:
    global _WORKER
    if _WORKER is not None:
        return _WORKER
    cfg_central = config.obter_configuracao_central_desktop()
    if not cfg_central.get("base_url") or not cfg_central.get(
        "installation_public_id"
    ):
        return None
    client = CentralClient.from_environment()
    worker = CentralDesktopWorker(
        client,
        poll_interval=int(os.getenv("OFP_CENTRAL_POLL_SECONDS", "120")),
    )

    def run_authenticated_worker() -> None:
        backoff = worker.poll_interval
        while not worker._stop_event.is_set():
            try:
                client.authenticate_installation()
                worker.run_forever()
                return
            except CentralClientError as exc:
                LOGGER.warning(
                    "Sincronização central indisponível; Desktop permanece offline."
                )
                worker._stop_event.wait(backoff * random.uniform(0.8, 1.2))
                backoff = (
                    worker.poll_interval
                    if not exc.retryable
                    else min(backoff * 2, 900)
                )
            except Exception:
                LOGGER.exception("Falha ao iniciar worker central.")
                worker._stop_event.wait(backoff)
                backoff = min(backoff * 2, 900)

    thread = threading.Thread(
        target=run_authenticated_worker,
        name="frs-central-desktop",
        daemon=True,
    )
    thread.start()
    _WORKER = worker
    return worker
