from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import uuid4


class CentralQueueConflict(RuntimeError):
    """Operação idempotente vinculada a conteúdo divergente."""


class CentralQueueService:
    def __init__(self, client: Any) -> None:
        self._client = client

    def enqueue_apk_request(
        self,
        *,
        oficina_id: str,
        usuario_id: str,
        idempotency_key: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        key = str(idempotency_key or "").strip()
        if len(key) < 16 or len(key) > 128:
            raise ValueError("Idempotency-Key inválida.")
        payload_copy = self._minimal_json(payload)
        payload_hash = self._hash_payload(payload_copy)
        request_id = str(uuid4())
        row = {
            "id": request_id,
            "oficina_id": oficina_id,
            "usuario_id": usuario_id,
            "idempotency_key": key,
            "tipo": "CRIAR_OS",
            "payload": payload_copy,
            "payload_hash": payload_hash,
            "estado": "PENDENTE",
        }
        try:
            response = self._client.table("apk_solicitacoes").insert(row).execute()
            created = list(getattr(response, "data", None) or [])
            if not created:
                raise RuntimeError("Solicitação não retornou registro persistido.")
            return dict(created[0])
        except Exception as exc:
            existing = self._first(
                "apk_solicitacoes",
                oficina_id=oficina_id,
                idempotency_key=key,
            )
            if existing:
                if (
                    str(existing.get("usuario_id") or "") != usuario_id
                    or str(existing.get("payload_hash") or "") != payload_hash
                ):
                    raise CentralQueueConflict(
                        "Idempotency-Key já usada com solicitação diferente."
                    ) from exc
                return existing
            raise

    def list_apk_requests(
        self, *, oficina_id: str, usuario_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        response = (
            self._client.table("apk_solicitacoes")
            .select(
                "id,estado,os_id,resultado,criado_em,processado_em,ack_em"
            )
            .eq("oficina_id", oficina_id)
            .eq("usuario_id", usuario_id)
            .order("criado_em", desc=True)
            .limit(max(1, min(int(limit), 100)))
            .execute()
        )
        return [dict(row) for row in (getattr(response, "data", None) or [])]

    def claim_apk_request(
        self, *, oficina_id: str, instalacao_id: str, lease_seconds: int = 90
    ) -> dict[str, Any] | None:
        return self._rpc_one(
            "frs_claim_apk_solicitacao",
            {
                "p_oficina_id": oficina_id,
                "p_instalacao_id": instalacao_id,
                "p_lease_segundos": lease_seconds,
            },
        )

    def ack_apk_request(
        self,
        *,
        request_id: str,
        oficina_id: str,
        instalacao_id: str,
        claim_id: str,
        fencing_version: int,
        os_id: int,
    ) -> dict[str, Any]:
        row = self._rpc_one(
            "frs_ack_apk_solicitacao",
            {
                "p_solicitacao_id": request_id,
                "p_oficina_id": oficina_id,
                "p_instalacao_id": instalacao_id,
                "p_claim_id": claim_id,
                "p_fencing_version": int(fencing_version),
                "p_os_id": int(os_id),
            },
        )
        if row is None:
            raise CentralQueueConflict("Solicitação não encontrada no ACK.")
        return row

    def enqueue_logistics_event(
        self,
        *,
        oficina_id: str,
        provider: str,
        provider_event_id: str,
        provider_operation_id: str | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        provider_norm = str(provider or "").strip().lower()
        event_id = str(provider_event_id or "").strip()
        if not provider_norm or not event_id:
            raise ValueError("provider e provider_event_id são obrigatórios.")
        row = {
            "oficina_id": oficina_id,
            "provider": provider_norm,
            "provider_event_id": event_id,
            "provider_operation_id": str(provider_operation_id or "").strip()
            or None,
            "tipo": str(event_type or "").strip()[:80] or "STATUS",
            "payload": self._minimal_json(payload),
            "payload_hash": self._hash_payload(payload),
            "estado": "PENDENTE",
        }
        try:
            response = (
                self._client.table("logistica_eventos_central")
                .insert(row)
                .execute()
            )
            created = list(getattr(response, "data", None) or [])
            if created:
                return dict(created[0])
        except Exception as exc:
            existing = self._first(
                "logistica_eventos_central",
                provider=provider_norm,
                provider_event_id=event_id,
            )
            if not existing:
                raise
            if (
                str(existing.get("oficina_id") or "") != oficina_id
                or str(existing.get("payload_hash") or "")
                != row["payload_hash"]
            ):
                raise CentralQueueConflict(
                    "Evento externo já pertence a outra operação."
                ) from exc
            return existing
        raise RuntimeError("Evento central não retornou registro persistido.")

    def claim_logistics_event(
        self, *, oficina_id: str, instalacao_id: str, lease_seconds: int = 90
    ) -> dict[str, Any] | None:
        return self._rpc_one(
            "frs_claim_logistica_evento",
            {
                "p_oficina_id": oficina_id,
                "p_instalacao_id": instalacao_id,
                "p_lease_segundos": lease_seconds,
            },
        )

    def ack_logistics_event(
        self,
        *,
        event_id: str,
        oficina_id: str,
        instalacao_id: str,
        claim_id: str,
        fencing_version: int,
    ) -> dict[str, Any]:
        row = self._rpc_one(
            "frs_ack_logistica_evento",
            {
                "p_evento_id": event_id,
                "p_oficina_id": oficina_id,
                "p_instalacao_id": instalacao_id,
                "p_claim_id": claim_id,
                "p_fencing_version": int(fencing_version),
            },
        )
        if row is None:
            raise CentralQueueConflict("Evento não encontrado no ACK.")
        return row

    def _rpc_one(
        self, function: str, parameters: dict[str, Any]
    ) -> dict[str, Any] | None:
        response = self._client.rpc(function, parameters).execute()
        data = getattr(response, "data", None)
        if data is None:
            return None
        if isinstance(data, list):
            return dict(data[0]) if data else None
        if isinstance(data, dict):
            return dict(data)
        raise RuntimeError(f"Resposta inválida da RPC {function}.")

    def _first(self, table: str, **filters: Any) -> dict[str, Any] | None:
        query = self._client.table(table).select("*")
        for field, value in filters.items():
            query = query.eq(field, value)
        response = query.limit(1).execute()
        rows = list(getattr(response, "data", None) or [])
        return dict(rows[0]) if rows else None

    @staticmethod
    def _minimal_json(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Payload deve ser um objeto.")
        serialized = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        if len(serialized) > 32 * 1024:
            raise ValueError("Payload excede 32 KiB.")
        return dict(json.loads(serialized.decode("utf-8")))

    @staticmethod
    def _hash_payload(payload: Any) -> str:
        normalized = json.dumps(
            payload or {},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
