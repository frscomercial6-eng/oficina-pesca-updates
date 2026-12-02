from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from infra.central_auth import (
    CentralAuthentication,
    CentralAuthenticationError,
)
from infra.identity_provisioning import ProtectedIdentity


class Response:
    def __init__(self, data):
        self.data = data


class Query:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}
        self.updates = None

    def select(self, _selection):
        return self

    def eq(self, field, value):
        self.filters[field] = value
        return self

    def update(self, values):
        self.updates = dict(values)
        return self

    def limit(self, _value):
        return self

    def execute(self):
        selected = [
            deepcopy(row)
            for row in self.rows
            if all(row.get(key) == value for key, value in self.filters.items())
        ]
        if self.updates is not None:
            for row in self.rows:
                if all(
                    row.get(key) == value
                    for key, value in self.filters.items()
                ):
                    row.update(self.updates)
            selected = [deepcopy(item) for item in self.rows if all(
                item.get(key) == value for key, value in self.filters.items()
            )]
        return Response(selected)


class Client:
    def __init__(self):
        self.rows = {
            "oficinas": [],
            "instalacoes": [],
            "dispositivos": [],
            "usuarios": [],
            "oficina_usuarios": [],
        }

    def table(self, name):
        return Query(self.rows[name])


class Identity:
    def __init__(self, client, identity):
        self._client = client
        self.identity = identity

    def autenticar_primeiro_dispositivo(self, **_kwargs):
        if isinstance(self.identity, Exception):
            raise self.identity
        return self.identity


@pytest.fixture()
def auth_data():
    client = Client()
    identity = ProtectedIdentity(
        oficina_id="oficina-a",
        instalacao_id="instalacao-a",
        dispositivo_id="dispositivo-a",
        versao_sessao=4,
    )
    client.rows["oficinas"] = [
        {"id": "oficina-a", "status": "ATIVA", "excluido_em": None}
    ]
    client.rows["instalacoes"] = [
        {
            "id": "instalacao-a",
            "oficina_id": "oficina-a",
            "status": "ATIVA",
        }
    ]
    client.rows["dispositivos"] = [
        {
            "id": "dispositivo-a",
            "instalacao_id": "instalacao-a",
            "status": "ATIVO",
            "versao_sessao": 4,
        }
    ]
    auth = CentralAuthentication(
        Identity(client, identity),
        secret="segredo-central-de-teste",
        access_minutes=10,
    )
    return auth, client


def test_installation_token_is_bound_and_revocation_is_checked(auth_data):
    auth, client = auth_data
    issued = auth.authenticate_installation(
        identificador_publico="inst-publica",
        credencial_instalacao="credencial",
        identificacao_tecnica="fingerprint",
        versao_sessao=4,
    )
    protected = auth.require_installation(issued["access_token"])
    assert protected.oficina_id == "oficina-a"

    client.rows["dispositivos"][0]["status"] = "REVOGADO"
    with pytest.raises(CentralAuthenticationError):
        auth.require_installation(issued["access_token"])

def test_installation_token_rejects_old_session_version(auth_data):
    auth, client = auth_data
    issued = auth.authenticate_installation(
        identificador_publico="inst-publica",
        credencial_instalacao="credencial",
        identificacao_tecnica="fingerprint",
        versao_sessao=4,
    )
    client.rows["dispositivos"][0]["versao_sessao"] = 5
    with pytest.raises(CentralAuthenticationError):
        auth.require_installation(issued["access_token"])


def test_apk_user_must_belong_to_selected_office(auth_data):
    auth, client = auth_data
    client.rows["usuarios"] = [
        {
            "id": "usuario-a",
            "email": "usuario@exemplo.test",
            "senha_hash": "hash",
            "ativo": True,
        }
    ]
    client.rows["oficina_usuarios"] = [
        {
            "usuario_id": "usuario-a",
            "oficina_id": "oficina-a",
            "perfil": "OPERADOR",
            "status": "ATIVO",
        },
        {
            "usuario_id": "usuario-a",
            "oficina_id": "oficina-b",
            "perfil": "OPERADOR",
            "status": "ATIVO",
        },
    ]

    result = auth.authenticate_apk_user(
        email="usuario@exemplo.test",
        senha_hash_checker=lambda stored: stored == "hash",
        oficina_id="oficina-b",
    )
    assert result["oficina_id"] == "oficina-b"

    with pytest.raises(CentralAuthenticationError):
        auth.authenticate_apk_user(
            email="usuario@exemplo.test",
            senha_hash_checker=lambda stored: stored == "hash",
            oficina_id="oficina-c",
        )

    with pytest.raises(CentralAuthenticationError):
        auth.authenticate_apk_user(
            email="usuario@exemplo.test",
            senha_hash_checker=lambda stored: stored == "hash",
        )


def test_installation_credential_cannot_supply_other_office(auth_data):
    auth, client = auth_data
    issued = auth.authenticate_installation(
        identificador_publico="inst-publica",
        credencial_instalacao="credencial",
        identificacao_tecnica="fingerprint",
        versao_sessao=4,
    )
    client.rows["instalacoes"][0]["oficina_id"] = "oficina-b"

    with pytest.raises(CentralAuthenticationError):
        auth.require_installation(issued["access_token"])
