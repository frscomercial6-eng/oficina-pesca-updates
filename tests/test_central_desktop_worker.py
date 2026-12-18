from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from uuid import uuid4

from core.central.desktop_worker import CentralDesktopWorker


class FakeClient:
    def __init__(self):
        self.request = None
        self.event = None
        self.fail_ack = False
        self.acked = []

    def claim_apk_request(self):
        return self.request

    def claim_logistics_event(self):
        return self.event

    def ack_apk_request(self, request_id, **kwargs):
        if self.fail_ack:
            raise RuntimeError("offline")
        self.acked.append(("apk", request_id, kwargs))
        self.request = None

    def ack_logistics_event(self, event_id, **kwargs):
        self.acked.append(("logistica", event_id, kwargs))
        self.event = None


@contextmanager
def database(path):
    connection = sqlite3.connect(path)
    try:
        yield connection
    finally:
        connection.close()


def setup_database(path):
    with database(path) as conn:
        conn.executescript(
            """
            CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor INTEGER);
            INSERT INTO configuracoes VALUES ('ultimo_orcamento', 500);
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY,
                cliente TEXT,
                telefone_cliente_whatsapp TEXT,
                equipamento TEXT,
                defeito TEXT,
                valor_total REAL,
                sinal REAL,
                saldo REAL,
                status TEXT,
                data TEXT,
                itens_detalhes TEXT,
                dados_adicionais TEXT
            );
            CREATE TABLE envios (
                id INTEGER PRIMARY KEY,
                provider TEXT,
                provider_shipment_id TEXT,
                status_envio TEXT,
                atualizado_em TEXT
            );
            CREATE TABLE envios_eventos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                event_id TEXT NOT NULL,
                status TEXT,
                payload_json TEXT,
                recebido_em TEXT,
                processado INTEGER DEFAULT 0,
                UNIQUE(provider, event_id)
            );
            """
        )
        conn.commit()


def apk_request():
    return {
        "id": str(uuid4()),
        "claim_id": str(uuid4()),
        "fencing_version": 2,
        "payload": {
            "cliente": {
                "nome": "Cliente Central",
                "telefone": "11999999999",
                "endereco": "Rua A",
            },
            "equipamentos": [
                {
                    "equipamento": "Carretilha",
                    "defeito": "Não gira",
                    "itens": [],
                }
            ],
        },
    }


def test_apk_is_committed_before_ack_and_retry_is_idempotent(
    tmp_path, monkeypatch
):
    path = tmp_path / "oficina.db"
    setup_database(path)

    @contextmanager
    def get_connection():
        with database(path) as conn:
            yield conn

    def save_official(os_id, _dados, cursor=None, **_kwargs):
        cursor.execute(
            """
            INSERT INTO orcamentos_aguardo (
                id, cliente, status
            ) VALUES (?, 'CLIENTE CENTRAL', 'AGUARDANDO')
            """,
            (os_id,),
        )

    monkeypatch.setattr(
        "core.central.desktop_worker.config.get_db_connection",
        get_connection,
    )
    monkeypatch.setattr(
        "core.central.desktop_worker.exigir_licenca_logistica",
        lambda: None,
    )
    monkeypatch.setattr(
        "core.central.desktop_worker.salvar_orcamento_aguardo_oficial",
        save_official,
    )
    monkeypatch.setattr(
        "core.central.desktop_worker.obter_proximo_numero_orcamento_oficial",
        lambda cursor: 501,
    )
    client = FakeClient()
    client.request = apk_request()
    client.fail_ack = True
    worker = CentralDesktopWorker(client, poll_interval=60)

    try:
        worker.run_once()
    except RuntimeError:
        pass

    with database(path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM central_apk_resultados"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM orcamentos_aguardo"
        ).fetchone()[0] == 1

    client.fail_ack = False
    worker.run_once()
    with database(path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM orcamentos_aguardo"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT ack_em IS NOT NULL FROM central_apk_resultados"
        ).fetchone()[0] == 1


def test_logistics_event_is_deduplicated_and_acked_after_local_commit(
    tmp_path, monkeypatch
):
    path = tmp_path / "oficina.db"
    setup_database(path)
    with database(path) as conn:
        conn.execute(
            "INSERT INTO envios VALUES (1, 'superfrete', 'op-1', 'ANTERIOR', '')"
        )
        conn.commit()

    @contextmanager
    def get_connection():
        with database(path) as conn:
            yield conn

    monkeypatch.setattr(
        "core.central.desktop_worker.config.get_db_connection",
        get_connection,
    )
    monkeypatch.setattr(
        "core.central.desktop_worker.exigir_licenca_logistica",
        lambda: None,
    )
    client = FakeClient()
    client.event = {
        "id": str(uuid4()),
        "claim_id": str(uuid4()),
        "fencing_version": 7,
        "provider": "superfrete",
        "provider_event_id": "evt-1",
        "provider_operation_id": "op-1",
        "tipo": "POSTADO",
        "payload": {"codigo": "BR123"},
    }
    worker = CentralDesktopWorker(client, poll_interval=60)

    worker.run_once()
    with database(path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM envios_eventos"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT status_envio FROM envios WHERE id = 1"
        ).fetchone()[0] == "POSTADO"
        assert conn.execute(
            "SELECT ack_em IS NOT NULL FROM central_logistica_resultados"
        ).fetchone()[0] == 1


def test_logistics_event_is_not_processed_without_local_license(
    tmp_path, monkeypatch
):
    path = tmp_path / "oficina.db"
    setup_database(path)

    @contextmanager
    def get_connection():
        with database(path) as conn:
            yield conn

    monkeypatch.setattr(
        "core.central.desktop_worker.config.get_db_connection",
        get_connection,
    )
    monkeypatch.setattr(
        "core.central.desktop_worker.exigir_licenca_logistica",
        lambda: (_ for _ in ()).throw(PermissionError("licença inativa")),
    )
    client = FakeClient()
    client.event = {
        "id": str(uuid4()),
        "claim_id": str(uuid4()),
        "fencing_version": 8,
        "provider": "superfrete",
        "provider_event_id": "evt-bloqueado",
        "provider_operation_id": "op-bloqueado",
        "tipo": "POSTADO",
        "payload": {},
    }
    worker = CentralDesktopWorker(client, poll_interval=60)

    try:
        worker.run_once()
    except PermissionError:
        pass
    assert client.acked == []
    with database(path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM envios_eventos"
        ).fetchone()[0] == 0

