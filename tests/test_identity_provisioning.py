from __future__ import annotations

from copy import deepcopy

import pytest

from infra import supabase_client
from infra.identity_provisioning import (
    IdentityConflictError,
    IdentityProvisioningService,
    IdentityValidationError,
)


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeQuery:
    def __init__(self, store, table):
        self.store = store
        self.table = table
        self.filters = {}
        self.pending_insert = None
        self.result_limit = None

    def select(self, _columns):
        return self

    def eq(self, field, value):
        self.filters[field] = value
        return self

    def limit(self, value):
        self.result_limit = int(value)
        return self

    def insert(self, values):
        self.pending_insert = dict(values)
        return self

    def execute(self):
        rows = self.store[self.table]
        if self.pending_insert is not None:
            row = deepcopy(self.pending_insert)
            rows.append(row)
            data = [deepcopy(row)]
        else:
            data = [
                deepcopy(row)
                for row in rows
                if all(row.get(key) == value for key, value in self.filters.items())
            ]
            if self.result_limit is not None:
                data = data[: self.result_limit]
        return FakeResponse(data)


class FakeClient:
    def __init__(self):
        self.data = {
            "oficinas": [],
            "instalacoes": [],
            "dispositivos": [],
        }

    def table(self, table):
        assert table in self.data
        return FakeQuery(self.data, table)


@pytest.fixture()
def service():
    events = []
    return (
        IdentityProvisioningService(
            FakeClient(),
            hmac_secret="segredo-apenas-teste",
            audit_callback=events.append,
        ),
        events,
    )


def provisionar_oficina(service):
    return service.provisionar_oficina(
        nome="Oficina Pescador",
        documento="12.345.678/0001-90",
        email="ADMIN@EXEMPLO.TEST",
        actor="admin-teste",
    )


def test_provisionamento_eh_idempotente_sem_gravar_credencial(service):
    identidade, eventos = service
    oficina = provisionar_oficina(identidade)
    instalacao = identidade.provisionar_instalacao(
        oficina_id=oficina["id"],
        credencial_instalacao="credencial-original",
        identificador_publico="inst-principal-01",
        actor="admin-teste",
    )
    novamente = identidade.provisionar_instalacao(
        oficina_id=oficina["id"],
        credencial_instalacao="credencial-original",
        identificador_publico="inst-principal-01",
        actor="admin-teste",
    )

    assert novamente["id"] == instalacao["id"]
    assert "credencial-original" not in instalacao.values()
    assert instalacao["credencial_instalacao_hash"].startswith(
        "hmac-sha256:"
    )
    assert any(
        evento["evento"] == "instalacao_provisionamento_idempotente"
        for evento in eventos
    )


def test_public_id_rejeita_credencial_diferente(service):
    identidade, _eventos = service
    oficina = provisionar_oficina(identidade)
    identidade.provisionar_instalacao(
        oficina_id=oficina["id"],
        credencial_instalacao="credencial-um",
        identificador_publico="inst-principal-01",
        actor="admin-teste",
    )

    with pytest.raises(IdentityConflictError):
        identidade.provisionar_instalacao(
            oficina_id=oficina["id"],
            credencial_instalacao="credencial-dois",
            identificador_publico="inst-principal-01",
            actor="admin-teste",
        )


def test_dispositivo_ativo_eh_idempotente(service):
    identidade, _eventos = service
    oficina = provisionar_oficina(identidade)
    instalacao = identidade.provisionar_instalacao(
        oficina_id=oficina["id"],
        credencial_instalacao="credencial-original",
        identificador_publico="inst-principal-01",
        actor="admin-teste",
    )
    primeiro = identidade.provisionar_dispositivo(
        instalacao_id=instalacao["id"],
        identificacao_tecnica="fingerprint-original",
        actor="admin-teste",
    )
    segundo = identidade.provisionar_dispositivo(
        instalacao_id=instalacao["id"],
        identificacao_tecnica="fingerprint-original",
        actor="admin-teste",
    )

    assert primeiro["id"] == segundo["id"]
    assert len(identidade._client.data["dispositivos"]) == 1


def test_historico_revogado_nao_bloqueia_novo_dispositivo(service):
    identidade, _eventos = service
    oficina = provisionar_oficina(identidade)
    instalacao = identidade.provisionar_instalacao(
        oficina_id=oficina["id"],
        credencial_instalacao="credencial-original",
        identificador_publico="inst-principal-01",
        actor="admin-teste",
    )
    antigo = identidade.provisionar_dispositivo(
        instalacao_id=instalacao["id"],
        identificacao_tecnica="fingerprint-original",
        actor="admin-teste",
    )
    antigo_id = antigo["id"]
    antigo_persistido = identidade._client.data["dispositivos"][0]
    antigo_persistido["status"] = "REVOGADO"
    antigo_persistido["revogado_em"] = "2026-12-01T00:00:00Z"

    novo = identidade.provisionar_dispositivo(
        instalacao_id=instalacao["id"],
        identificacao_tecnica="fingerprint-original",
        actor="admin-teste",
    )

    assert novo["id"] != antigo_id
    assert len(identidade._client.data["dispositivos"]) == 2


def test_validacao_rejeita_credencial_oficina_e_sessao_invalidas(service):
    identidade, _eventos = service
    oficina = provisionar_oficina(identidade)
    instalacao = identidade.provisionar_instalacao(
        oficina_id=oficina["id"],
        credencial_instalacao="credencial-original",
        identificador_publico="inst-principal-01",
        actor="admin-teste",
    )
    dispositivo = identidade.provisionar_dispositivo(
        instalacao_id=instalacao["id"],
        identificacao_tecnica="fingerprint-original",
        actor="admin-teste",
    )

    protegido = identidade.validar_identidade_protegida(
        identificador_publico=instalacao["identificador_publico"],
        credencial_instalacao="credencial-original",
        identificacao_tecnica="fingerprint-original",
        versao_sessao=dispositivo["versao_sessao"],
    )
    assert protegido.oficina_id == oficina["id"]

    with pytest.raises(IdentityValidationError):
        identidade.validar_identidade_protegida(
            identificador_publico=instalacao["identificador_publico"],
            credencial_instalacao="credencial-errada",
            identificacao_tecnica="fingerprint-original",
            versao_sessao=1,
        )

    identidade._client.data["oficinas"][0]["status"] = "BLOQUEADA"
    with pytest.raises(IdentityValidationError):
        identidade.validar_identidade_protegida(
            identificador_publico=instalacao["identificador_publico"],
            credencial_instalacao="credencial-original",
            identificacao_tecnica="fingerprint-original",
            versao_sessao=1,
        )


def test_validacao_rejeita_documento_email_e_uuid_invalidos(service):
    identidade, _eventos = service
    with pytest.raises(IdentityValidationError):
        identidade.provisionar_oficina(
            nome="Oficina inválida",
            documento="123",
            email="email-invalido",
            actor="admin-teste",
        )

    with pytest.raises(IdentityValidationError):
        identidade.provisionar_instalacao(
            oficina_id="nao-e-uuid",
            credencial_instalacao="credencial",
            actor="admin-teste",
        )


def test_identificador_publico_usa_credencial_para_resolver_oficina():
    identidade = IdentityProvisioningService(
        FakeClient(),
        hmac_secret="segredo-apenas-teste",
        audit_callback=lambda _evento: None,
    )
    oficina_um = identidade.provisionar_oficina(
        nome="Oficina Um",
        documento="12.345.678/0001-90",
        email="um@exemplo.test",
        actor="admin-teste",
    )
    oficina_dois = identidade.provisionar_oficina(
        nome="Oficina Dois",
        documento="98.765.432/0001-10",
        email="dois@exemplo.test",
        actor="admin-teste",
    )
    instalacao_um = identidade.provisionar_instalacao(
        oficina_id=oficina_um["id"],
        credencial_instalacao="credencial-um",
        identificador_publico="inst-compartilhada",
        actor="admin-teste",
    )
    instalacao_dois = identidade.provisionar_instalacao(
        oficina_id=oficina_dois["id"],
        credencial_instalacao="credencial-dois",
        identificador_publico="inst-compartilhada",
        actor="admin-teste",
    )
    identidade.provisionar_dispositivo(
        instalacao_id=instalacao_dois["id"],
        identificacao_tecnica="dispositivo-dois",
        actor="admin-teste",
    )

    protegido = identidade.validar_identidade_protegida(
        identificador_publico="inst-compartilhada",
        credencial_instalacao="credencial-dois",
        identificacao_tecnica="dispositivo-dois",
        versao_sessao=1,
    )

    assert protegido.oficina_id == oficina_dois["id"]
    assert protegido.instalacao_id == instalacao_dois["id"]
    assert protegido.instalacao_id != instalacao_um["id"]


def test_ator_invalido_nao_chega_a_gravar(service):
    identidade, _eventos = service

    with pytest.raises(IdentityValidationError):
        identidade.provisionar_oficina(
            nome="Oficina Sem Auditoria",
            documento=None,
            email=None,
            actor=" ",
        )

    assert identidade._client.data["oficinas"] == []


def test_cliente_admin_exige_service_role(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://projeto.exemplo.test")
    monkeypatch.setenv("SUPABASE_KEY", "chave-nao-administrativa")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)

    with pytest.raises(RuntimeError, match="SUPABASE_SERVICE_ROLE_KEY"):
        supabase_client.get_supabase_admin_client()


def test_cliente_admin_usa_somente_service_role(monkeypatch):
    chamadas = []
    monkeypatch.setenv("SUPABASE_URL", "https://projeto.exemplo.test")
    monkeypatch.setenv("SUPABASE_KEY", "chave-nao-administrativa")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-role-teste")
    monkeypatch.setattr(
        supabase_client,
        "create_client",
        lambda url, chave: chamadas.append((url, chave)) or "cliente",
    )

    resultado = supabase_client.get_supabase_admin_client()

    assert resultado == "cliente"
    assert chamadas == [
        ("https://projeto.exemplo.test", "service-role-teste")
    ]


def test_primeiro_acesso_cria_dispositivo_mas_revogado_nao_retorna(service):
    identidade, _eventos = service
    oficina = provisionar_oficina(identidade)
    instalacao = identidade.provisionar_instalacao(
        oficina_id=oficina["id"],
        credencial_instalacao="credencial-original",
        identificador_publico="inst-principal-01",
        actor="admin-teste",
    )

    protected = identidade.autenticar_primeiro_dispositivo(
        identificador_publico=instalacao["identificador_publico"],
        credencial_instalacao="credencial-original",
        identificacao_tecnica="fingerprint-original",
        versao_sessao=1,
    )
    assert protected.instalacao_id == instalacao["id"]
    assert len(identidade._client.data["dispositivos"]) == 1

    identidade._client.data["dispositivos"][0]["status"] = "REVOGADO"
    identidade._client.data["dispositivos"][0]["revogado_em"] = (
        "2026-12-01T00:00:00Z"
    )
    with pytest.raises(IdentityValidationError):
        identidade.autenticar_primeiro_dispositivo(
            identificador_publico=instalacao["identificador_publico"],
            credencial_instalacao="credencial-original",
            identificacao_tecnica="fingerprint-original",
            versao_sessao=1,
        )


def test_oficina_sem_documento_reutiliza_email_idempotentemente(service):
    identidade, _eventos = service
    first = identidade.provisionar_oficina(
        nome="Oficina Sem Documento",
        documento=None,
        email="oficina@example.com",
        actor="admin-teste",
    )
    second = identidade.provisionar_oficina(
        nome="Oficina Sem Documento",
        documento=None,
        email="OFICINA@EXAMPLE.COM",
        actor="admin-teste",
    )
    assert first["id"] == second["id"]
    assert len(identidade._client.data["oficinas"]) == 1


def test_oficina_sem_documento_e_email_nao_e_provisionada(service):
    identidade, _eventos = service
    with pytest.raises(IdentityValidationError):
        identidade.provisionar_oficina(
            nome="Cadastro Incompleto",
            documento=None,
            email=None,
            actor="admin-teste",
        )
    assert identidade._client.data["oficinas"] == []
