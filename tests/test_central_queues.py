from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from infra.central_queue_service import CentralQueueConflict, CentralQueueService


class Response:
    def __init__(self, data):
        self.data = data


class Query:
    def __init__(self, client, table):
        self.client = client
        self.table = table
        self.filters = {}
        self.inserted = None
        self.selection = "*"
        self.ordering = None
        self.limit_count = None

    def select(self, selection):
        self.selection = selection
        return self

    def eq(self, field, value):
        self.filters[field] = value
        return self

    def order(self, field, desc=False):
        self.ordering = (field, desc)
        return self

    def limit(self, value):
        self.limit_count = int(value)
        return self

    def insert(self, row):
        self.inserted = dict(row)
        return self

    def execute(self):
        rows = self.client.rows.setdefault(self.table, [])
        if self.inserted is not None:
            if self.table == "apk_solicitacoes":
                duplicate = next(
                    (
                        item
                        for item in rows
                        if item["oficina_id"] == self.inserted["oficina_id"]
                        and item["idempotency_key"]
                        == self.inserted["idempotency_key"]
                    ),
                    None,
                )
                if duplicate:
                    raise RuntimeError("23505 duplicate")
            if self.table == "logistica_eventos_central":
                self.inserted.setdefault("id", str(uuid4()))
                duplicate = next(
                    (
                        item
                        for item in rows
                        if item["provider"] == self.inserted["provider"]
                        and item["provider_event_id"]
                        == self.inserted["provider_event_id"]
                    ),
                    None,
                )
                if duplicate:
                    raise RuntimeError("23505 duplicate")
            self.inserted.setdefault("id", str(uuid4()))
            rows.append(deepcopy(self.inserted))
            return Response([deepcopy(self.inserted)])
        data = [
            deepcopy(row)
            for row in rows
            if all(row.get(key) == value for key, value in self.filters.items())
        ]
        if self.ordering:
            field, desc = self.ordering
            data.sort(key=lambda item: str(item.get(field) or ""), reverse=desc)
        if self.limit_count is not None:
            data = data[: self.limit_count]
        return Response(data)


class FakeClient:
    def __init__(self):
        self.rows = {
            "apk_solicitacoes": [],
            "logistica_eventos_central": [],
        }
        self.rpc_handlers = {}

    def table(self, table):
        return Query(self, table)

    def rpc(self, name, args):
        return SimpleNamespace(
            execute=lambda: Response(self.rpc_handlers[name](args))
        )


def test_apk_request_is_idempotent_by_office():
    client = FakeClient()
    service = CentralQueueService(client)
    key = "request-" + "x" * 24
    payload = {"cliente": {"nome": "Cliente"}, "equipamentos": []}

    first = service.enqueue_apk_request(
        oficina_id="oficina-a",
        usuario_id="usuario-a",
        idempotency_key=key,
        payload=payload,
    )
    second = service.enqueue_apk_request(
        oficina_id="oficina-a",
        usuario_id="usuario-a",
        idempotency_key=key,
        payload=payload,
    )

    assert first["id"] == second["id"]
    assert len(client.rows["apk_solicitacoes"]) == 1


def test_same_idempotency_key_cannot_cross_user_or_content():
    service = CentralQueueService(FakeClient())
    key = "request-" + "x" * 24
    service.enqueue_apk_request(
        oficina_id="oficina-a",
        usuario_id="usuario-a",
        idempotency_key=key,
        payload={"equipamentos": []},
    )


def test_apk_retry_after_ack_uses_hash_after_payload_cleanup():
    client = FakeClient()
    service = CentralQueueService(client)
    key = "request-" + "y" * 24
    payload = {"equipamentos": []}
    first = service.enqueue_apk_request(
    oficina_id="oficina-a",
    usuario_id="usuario-a",
    idempotency_key=key,
    payload=payload,
    )
    persisted = client.rows["apk_solicitacoes"][0]
    persisted["estado"] = "CONCLUIDA"
    persisted["payload"] = None

    repeated = service.enqueue_apk_request(
    oficina_id="oficina-a",
    usuario_id="usuario-a",
    idempotency_key=key,
    payload=payload,
    )
    assert repeated["id"] == first["id"]
    assert len(client.rows["apk_solicitacoes"]) == 1

    with pytest.raises(CentralQueueConflict):
        service.enqueue_apk_request(
            oficina_id="oficina-a",
            usuario_id="usuario-b",
            idempotency_key=key,
            payload={"equipamentos": []},
        )

    with pytest.raises(CentralQueueConflict):
        service.enqueue_apk_request(
            oficina_id="oficina-a",
            usuario_id="usuario-a",
            idempotency_key=key,
            payload={"equipamentos": [{"equipamento": "outro"}]},
        )


def test_offices_are_isolated_even_with_same_idempotency_key():
    client = FakeClient()
    service = CentralQueueService(client)
    key = "request-" + "x" * 24
    first = service.enqueue_apk_request(
        oficina_id="oficina-a",
        usuario_id="usuario-a",
        idempotency_key=key,
        payload={"equipamentos": []},
    )
    second = service.enqueue_apk_request(
        oficina_id="oficina-b",
        usuario_id="usuario-b",
        idempotency_key=key,
        payload={"equipamentos": []},
    )
    assert first["id"] != second["id"]


def test_claim_and_ack_require_fencing_in_rpc_parameters():
    client = FakeClient()
    claim = {
        "id": str(uuid4()),
        "claim_id": str(uuid4()),
        "fencing_version": 3,
    }
    client.rpc_handlers["frs_claim_apk_solicitacao"] = lambda args: claim
    client.rpc_handlers["frs_ack_apk_solicitacao"] = lambda args: {
        **claim,
        "os_id": args["p_os_id"],
        "estado": "CONCLUIDA",
    }
    service = CentralQueueService(client)

    claimed = service.claim_apk_request(
        oficina_id="oficina-a",
        instalacao_id="instalacao-a",
    )
    acked = service.ack_apk_request(
        request_id=claimed["id"],
        oficina_id="oficina-a",
        instalacao_id="instalacao-a",
        claim_id=claimed["claim_id"],
        fencing_version=claimed["fencing_version"],
        os_id=501,
    )

    assert acked["estado"] == "CONCLUIDA"
    assert acked["os_id"] == 501


def test_logistics_event_deduplicates_by_provider_event():
    client = FakeClient()
    service = CentralQueueService(client)
    first = service.enqueue_logistics_event(
        oficina_id="oficina-a",
        provider="Melhor_Envio",
        provider_event_id="evt-1",
        provider_operation_id="op-1",
        event_type="POSTADO",
        payload={"codigo": "POSTADO"},
    )
    second = service.enqueue_logistics_event(
        oficina_id="oficina-a",
        provider="melhor_envio",
        provider_event_id="evt-1",
        provider_operation_id="op-1",
        event_type="POSTADO",
        payload={"codigo": "POSTADO"},
    )
    assert first["id"] == second["id"]
    assert len(client.rows["logistica_eventos_central"]) == 1
