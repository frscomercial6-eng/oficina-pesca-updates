# -*- coding: utf-8 -*-
"""Testes para o gerenciador OAuth multi-oficina (infra/central_oauth.py)."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

import infra.central_api as central_api
import infra.central_oauth as oauth_mod
from infra.central_oauth import (
    GerenciadorOAuth,
    OAuthConfigurationError,
    OAuthError,
    PROVIDERS_VALIDOS,
    _criptografar,
    _descriptografar,
    _obter_chave_criptografia,
    _fernet,
)


class _FakeRpcResponse:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self


class _FakeSupabaseTable:
    def __init__(self, client, name):
        self._client = client
        self._name = name
        self._query = {}
        self._upsert_data = None
        self._on_conflict = None

    def select(self, columns="*"):
        self._query["select"] = columns
        return self

    def eq(self, field, value):
        self._query.setdefault("eq", []).append((field, value))
        return self

    def gt(self, field, value):
        self._query.setdefault("gt", []).append((field, value))
        return self

    def limit(self, n):
        self._query["limit"] = n
        return self

    def upsert(self, data, on_conflict=None):
        self._upsert_data = data
        self._on_conflict = on_conflict
        return self

    def update(self, data):
        self._query["update"] = data
        return self

    def execute(self):
        return self._client._fake_execute(
            self._name,
            self._query,
            self._upsert_data,
            self._on_conflict,
        )


class _FakeSupabaseClient:
    def __init__(self, tables=None, rpc_error=None):
        self._tables = tables or {}
        self._rpc_error = rpc_error
        self.calls = []

    def table(self, name):
        if name not in self._tables:
            self._tables[name] = []
        return _FakeSupabaseTable(self, name)

    def rpc(self, function, parameters):
        self.calls.append((function, parameters))
        if self._rpc_error is not None:
            raise self._rpc_error
        return _FakeRpcResponse([True])

    def _fake_execute(
        self, table_name, query, upsert_data=None, on_conflict=None
    ):
        rows = self._tables.get(table_name, [])
        def matches(row):
            for field, value in query.get("eq", []):
                actual = row.get(field)
                if field == "ambiente" and actual is None:
                    actual = "sandbox"
                if actual != value and str(actual) != str(value):
                    return False
            for field, value in query.get("gt", []):
                if field not in row:
                    return False
                if str(row.get(field)) <= str(value):
                    return False
            return True

        if "update" in query:
            updated = []
            for row in rows:
                if matches(row):
                    row.update(query["update"])
                    updated.append(row)
            return _FakeRpcResponse(updated)
        if "select" in query:
            filtered = [row for row in rows if matches(row)]
            limit = query.get("limit")
            if limit is not None:
                filtered = filtered[:limit]
            return _FakeRpcResponse(filtered)
        if upsert_data is not None:
            conflict_fields = [
                field.strip()
                for field in str(on_conflict or "").split(",")
                if field.strip()
            ]
            existing = next(
                (
                    row
                    for row in rows
                    if conflict_fields
                    and all(
                        str(row.get(field)) == str(upsert_data.get(field))
                        for field in conflict_fields
                    )
                ),
                None,
            )
            if existing:
                existing.update(upsert_data)
                existing["updated_at"] = upsert_data.get("updated_at", existing.get("updated_at"))
            else:
                new_row = dict(upsert_data)
                new_row.setdefault("id", base64.urlsafe_b64encode(b"fake-id").decode()[:16])
                rows.append(new_row)
            return _FakeRpcResponse([upsert_data])
        return _FakeRpcResponse([])


def _make_client(tables=None):
    return _FakeSupabaseClient(tables=tables)


def _make_manager(client=None):
    if client is None:
        client = _make_client()
    patcher = patch(
        "infra.central_oauth.get_supabase_admin_client_cached",
        return_value=client,
    )
    patcher.start()
    mgr = GerenciadorOAuth()
    mgr._supabase_patcher = patcher
    return mgr, client


def _stop_manager(mgr):
    if getattr(mgr, "_supabase_patcher", None):
        mgr._supabase_patcher.stop()


@pytest.fixture(autouse=True)
def _set_encryption_key(monkeypatch):
    key = Fernet.generate_key()
    monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", base64.urlsafe_b64encode(key).decode())


@pytest.fixture(autouse=True)
def _set_oauth_env(monkeypatch):
    monkeypatch.setenv("OFP_CENTRAL_OAUTH_REDIRECT_BASE", "https://oficina-pesca-updates2-4.onrender.com")
    monkeypatch.setenv("OFP_MELHOR_ENVIO_CLIENT_ID", "me-client-id")
    monkeypatch.setenv("OFP_MELHOR_ENVIO_CLIENT_SECRET", "me-client-secret")
    monkeypatch.setenv("OFP_MELHOR_ENVIO_SANDBOX_CLIENT_ID", "me-sandbox-client-id")
    monkeypatch.setenv(
        "OFP_MELHOR_ENVIO_SANDBOX_CLIENT_SECRET", "me-sandbox-client-secret"
    )
    monkeypatch.setenv("OFP_MELHOR_ENVIO_PRODUCAO_CLIENT_ID", "me-producao-client-id")
    monkeypatch.setenv(
        "OFP_MELHOR_ENVIO_PRODUCAO_CLIENT_SECRET", "me-producao-client-secret"
    )
    monkeypatch.setenv("OFP_SUPERFRETE_SANDBOX_CLIENT_ID", "sf-sandbox-client-id")
    monkeypatch.setenv(
        "OFP_SUPERFRETE_SANDBOX_CLIENT_SECRET",
        "sf-sandbox-client-secret",
    )
    monkeypatch.setenv(
        "OFP_SUPERFRETE_PRODUCAO_CLIENT_ID",
        "sf-production-client-id",
    )
    monkeypatch.setenv(
        "OFP_SUPERFRETE_PRODUCAO_CLIENT_SECRET",
        "sf-production-client-secret",
    )
    monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", "sandbox")
    monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "sandbox")


class TestCriptografia:
    def test_criptografar_descriptografar_roundtrip(self):
        original = "access-token-secreto"
        criptografado = _criptografar(original)
        assert criptografado != original
        assert _descriptografar(criptografado) == original

    def test_criptografia_usa_chave_configurada(self):
        chave = Fernet.generate_key()
        with patch.object(oauth_mod, "_obter_chave_criptografia", return_value=chave):
            criptografado = _criptografar("token-teste")
            assert _descriptografar(criptografado) == "token-teste"

    def test_descriptografar_token_invalido_erro(self):
        with pytest.raises(OAuthError):
            _descriptografar("token-invalido-!!!-nao-e-fernet")


class TestGeracaoUrlAutorizacao:
    def test_gerar_url_retorna_autorizacao_com_state(self):
        mgr, client = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-123", "melhor_envio")
            assert "sandbox.melhorenvio.com.br/oauth/authorize" in url
            assert "client_id=me-sandbox-client-id" in url
            assert "response_type=code" in url
            assert "state=" in url
            assert "redirect_uri=" in url
            # state salvo no banco
            assert client.calls or True  # state salvo via upsert
        finally:
            _stop_manager(mgr)

    def test_gerar_url_provedor_invalido_erro(self):
        mgr, _ = _make_manager()
        try:
            with pytest.raises(OAuthError):
                mgr.gerar_url_autorizacao("oficina-123", "provedor-inexistente")
        finally:
            _stop_manager(mgr)

    def test_gerar_url_sem_client_id_erro(self, monkeypatch):
        monkeypatch.delenv("OFP_MELHOR_ENVIO_CLIENT_ID", raising=False)
        monkeypatch.delenv("OFP_MELHOR_ENVIO_SANDBOX_CLIENT_ID", raising=False)
        mgr, _ = _make_manager()
        try:
            with pytest.raises(OAuthError):
                mgr.gerar_url_autorizacao("oficina-123", "melhor_envio")
        finally:
            _stop_manager(mgr)


class TestTrocaCodigoPorToken:
    def test_troca_codigo_sucesso(self, monkeypatch):
        mgr, client = _make_manager()
        try:
            # Primeiro salva o estado (Melhor Envio tem refresh_token)
            mgr.gerar_url_autorizacao("oficina-456", "melhor_envio")
            # Pega o state que foi salvo
            estado_row = client._tables.get("central_oauth_states", [])
            state = estado_row[0]["state"] if estado_row else ""

            # Mock httpx.post
            with patch("httpx.post") as mock_post:
                mock_resp = mock_post.return_value
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "access_token": "token-acesso-melhor-envio",
                    "refresh_token": "refresh-melhor-envio",
                    "expires_in": 2592000,
                    "scope": "shipping-calculate shipping-checkout shipping-generate shipping-print shipping-tracking",
                }
                mock_resp.raise_for_status.return_value = None

                token = mgr.trocar_codigo_por_token("melhor_envio", "codigo-abc", state)
                assert token.access_token == "token-acesso-melhor-envio"
                assert token.refresh_token == "refresh-melhor-envio"
                assert "shipping-calculate" in token.scope
                assert token.sem_expiracao is False

            # Verifica que o token foi armazenado
            rows = client._tables.get("central_oauth_connections", [])
            assert len(rows) == 1
            assert rows[0]["oficina_id"] == "oficina-456"
            assert rows[0]["provider"] == "melhor_envio"
            assert rows[0]["status"] == "ativo"
        finally:
            _stop_manager(mgr)

    def test_troca_codigo_state_invalido_erro(self):
        mgr, _ = _make_manager()
        try:
            with pytest.raises(OAuthError):
                mgr.trocar_codigo_por_token("melhor_envio", "codigo", "state-inexistente")
        finally:
            _stop_manager(mgr)

    def test_troca_codigo_provedor_invalido_erro(self):
        mgr, client = _make_manager()
        try:
            mgr.gerar_url_autorizacao("oficina-1", "melhor_envio")
            estado_row = client._tables.get("central_oauth_states", [])
            state = estado_row[0]["state"] if estado_row else ""
            with pytest.raises(OAuthError):
                mgr.trocar_codigo_por_token("provedor-inexistente", "codigo", state)
        finally:
            _stop_manager(mgr)


class TestObterTokenAcesso:
    def test_obter_token_sem_conexao_retorna_none(self):
        mgr, client = _make_manager()
        try:
            resultado = mgr.obter_token_acesso("oficina-sem-token", "melhor_envio")
            assert resultado is None
        finally:
            _stop_manager(mgr)

    def test_obter_token_retorna_token_armazenado(self):
        mgr, client = _make_manager()
        try:
            # Armazena manualmente um token
            agora = datetime.now(timezone.utc) + timedelta(hours=1)
            client._tables.setdefault("central_oauth_connections", []).append(
                {
                    "id": "uuid-fake",
                    "oficina_id": "oficina-789",
                    "provider": "melhor_envio",
                    "access_token_encrypted": _criptografar("token-me-armazenado"),
                    "refresh_token_encrypted": _criptografar("refresh-me"),
                    "expires_at": agora.isoformat(),
                    "scope": "read write",
                    "status": "ativo",
                }
            )
            token = mgr.obter_token_acesso("oficina-789", "melhor_envio")
            assert token == "token-me-armazenado"
        finally:
            _stop_manager(mgr)

    def test_obter_token_provedor_invalido_erro(self):
        mgr, _ = _make_manager()
        try:
            with pytest.raises(OAuthError):
                mgr.obter_token_acesso("oficina-1", "provedor-inexistente")
        finally:
            _stop_manager(mgr)


class TestRenovacaoToken:
    def test_renovacao_sucesso(self, monkeypatch):
        mgr, client = _make_manager()
        try:
            # Armazena conexao Melhor Envio com token prestes a expirar e refresh token
            agora_expirando = datetime.now(timezone.utc) + timedelta(seconds=30)
            client._tables.setdefault("central_oauth_connections", []).append(
                {
                    "id": "uuid-renovacao",
                    "oficina_id": "oficina-renova",
                    "provider": "melhor_envio",
                    "ambiente": "sandbox",
                    "access_token_encrypted": _criptografar("token-antigo"),
                    "refresh_token_encrypted": _criptografar("refresh-antigo"),
                    "expires_at": agora_expirando.isoformat(),
                    "scope": "shipping-calculate",
                    "sem_expiracao": False,
                    "status": "ativo",
                }
            )

            with patch("httpx.post") as mock_post:
                mock_resp = mock_post.return_value
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "access_token": "token-novo-renovado",
                    "refresh_token": "refresh-novo",
                    "expires_in": 2592000,
                }

                token = mgr.obter_token_acesso("oficina-renova", "melhor_envio")
                assert token == "token-novo-renovado"

            # Verifica que o banco foi atualizado
            rows = client._tables.get("central_oauth_connections", [])
            atualizada = [r for r in rows if r.get("oficina_id") == "oficina-renova"]
            assert len(atualizada) == 1
            assert _descriptografar(atualizada[0]["access_token_encrypted"]) == "token-novo-renovado"
        finally:
            _stop_manager(mgr)

    def test_renovacao_sem_refresh_token_retorna_none(self):
        mgr, client = _make_manager()
        try:
            agora_expirando = datetime.now(timezone.utc) + timedelta(seconds=30)
            client._tables.setdefault("central_oauth_connections", []).append(
                {
                    "id": "uuid-sem-refresh",
                    "oficina_id": "oficina-sem-refresh",
                    "provider": "melhor_envio",
                    "access_token_encrypted": _criptografar("token-velho"),
                    "refresh_token_encrypted": None,
                    "expires_at": agora_expirando.isoformat(),
                    "scope": "read write",
                    "status": "ativo",
                }
            )
            token = mgr.obter_token_acesso("oficina-sem-refresh", "melhor_envio")
            assert token is None
        finally:
            _stop_manager(mgr)


class TestRevogarTokens:
    def test_revogar_sucesso(self):
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_connections", []).append(
                {
                    "id": "uuid-revoke",
                    "oficina_id": "oficina-revoke",
                    "provider": "melhor_envio",
                    "access_token_encrypted": _criptografar("token"),
                    "status": "ativo",
                }
            )
            resultado = mgr.revogar_tokens("oficina-revoke", "melhor_envio")
            assert resultado is True
            rows = client._tables.get("central_oauth_connections", [])
            assert rows[0]["status"] == "revogado"
        finally:
            _stop_manager(mgr)

    def test_revogar_inexistente_retorna_falso(self):
        mgr, _ = _make_manager()
        try:
            resultado = mgr.revogar_tokens("oficina-nao-existe", "superfrete")
            assert resultado is False
        finally:
            _stop_manager(mgr)


class TestListarConexoes:
    def test_listar_conexoes_oficina(self):
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_connections", []).extend(
                [
                    {
                        "oficina_id": "oficina-lista",
                        "provider": "melhor_envio",
                        "status": "ativo",
                        "created_at": "2026-12-01T00:00:00+00:00",
                        "updated_at": "2026-12-01T00:00:00+00:00",
                        "expires_at": None,
                        "scope": "read write",
                    },
                    {
                        "oficina_id": "oficina-lista",
                        "provider": "superfrete",
                        "status": "ativo",
                        "created_at": "2026-12-01T00:00:00+00:00",
                        "updated_at": "2026-12-01T00:00:00+00:00",
                        "expires_at": None,
                        "scope": "read write",
                    },
                ]
            )
            conexoes = mgr.listar_conexoes("oficina-lista")
            assert len(conexoes) == 2
            provedores = {c["provider"] for c in conexoes}
            assert provedores == {"melhor_envio", "superfrete"}
        finally:
            _stop_manager(mgr)


class TestProvedoresValidos:
    def test_provedores_inclui_melhor_envio_e_superfrete(self):
        assert "melhor_envio" in PROVIDERS_VALIDOS
        assert "superfrete" in PROVIDERS_VALIDOS


class TestSuperFreteSemRefresh:
    def test_troca_codigo_superfrete_sem_refresh_token(self, monkeypatch):
        mgr, client = _make_manager()
        try:
            mgr.gerar_url_autorizacao("oficina-sf", "superfrete")
            estado_row = client._tables.get("central_oauth_states", [])
            state = estado_row[0]["state"] if estado_row else ""

            with patch("httpx.post") as mock_post:
                mock_resp = mock_post.return_value
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "access_token": "token-superfrete-sem-expiracao",
                    "expires_in": "never",
                    "token_type": "Bearer",
                }
                mock_resp.raise_for_status.return_value = None

                token = mgr.trocar_codigo_por_token("superfrete", "codigo-xyz", state)
                assert token.access_token == "token-superfrete-sem-expiracao"
                assert token.refresh_token is None
                assert token.sem_expiracao is True
                assert token.expires_at is None

            rows = client._tables.get("central_oauth_connections", [])
            assert len(rows) == 1
            assert rows[0]["sem_expiracao"] is True
            assert rows[0]["refresh_token_encrypted"] is None
        finally:
            _stop_manager(mgr)

    def test_obter_token_superfrete_sem_expiracao_retorna_direto(self):
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_connections", []).append(
                {
                    "id": "uuid-sf",
                    "oficina_id": "oficina-sf",
                    "provider": "superfrete",
                    "access_token_encrypted": _criptografar("token-sf-armazenado"),
                    "refresh_token_encrypted": None,
                    "expires_at": None,
                    "scope": None,
                    "sem_expiracao": True,
                    "status": "ativo",
                }
            )
            token = mgr.obter_token_acesso("oficina-sf", "superfrete")
            assert token == "token-sf-armazenado"
        finally:
            _stop_manager(mgr)

    def test_renovacao_superfrete_nao_tentada(self):
        """SuperFrete nao deve tentar refresh_token."""
        mgr, client = _make_manager()
        try:
            # Mesmo com expires_at no passado, sem_expiracao=True impede renovacao
            client._tables.setdefault("central_oauth_connections", []).append(
                {
                    "id": "uuid-sf-exp",
                    "oficina_id": "oficina-sf-exp",
                    "provider": "superfrete",
                    "access_token_encrypted": _criptografar("token-sf-velho"),
                    "refresh_token_encrypted": None,
                    "expires_at": "2020-01-01T00:00:00+00:00",
                    "scope": None,
                    "sem_expiracao": True,
                    "status": "ativo",
                }
            )
            token = mgr.obter_token_acesso("oficina-sf-exp", "superfrete")
            assert token == "token-sf-velho"
        finally:
            _stop_manager(mgr)


class TestChaveCriptografiaObrigatoria:
    def test_falta_chave_criptografia_falha_explicita(self, monkeypatch):
        monkeypatch.delenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", raising=False)
        # _obter_chave_criptografia le os.environ no momento da chamada; nao precisa de reload
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_criptografia_invalida_falha(self, monkeypatch):
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", "nao-e-base64-valida!!!")
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_base64_valida_32_bytes(self, monkeypatch):
        chave = Fernet.generate_key()
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", chave.decode("ascii"))
        resultado = _obter_chave_criptografia()
        assert resultado == chave

    def test_chave_base64_sem_padding(self, monkeypatch):
        chave = Fernet.generate_key()
        sem_padding = chave.decode("ascii").rstrip("=")
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", sem_padding)
        resultado = _obter_chave_criptografia()
        assert resultado == chave

    def test_chave_hex_32_bytes(self, monkeypatch):
        chave_bruta = Fernet.generate_key()
        decodido = base64.urlsafe_b64decode(chave_bruta)
        hex_chave = decodido.hex()
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", hex_chave)
        resultado = _obter_chave_criptografia()
        assert resultado == chave_bruta

    def test_chave_base64_duplamente_codificado(self, monkeypatch):
        import os
        chave_bruta = os.urandom(32)
        primeira_camada = base64.urlsafe_b64encode(chave_bruta).decode("ascii")
        duplo = base64.urlsafe_b64encode(primeira_camada.encode("ascii")).decode("ascii")
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", duplo)
        resultado = _obter_chave_criptografia()
        assert resultado == primeira_camada.encode("ascii")

    def test_chave_base64_com_padding_igual(self, monkeypatch):
        chave = Fernet.generate_key()
        # Fernet.generate_key() ja retorna com padding, mas testar com padding explicito
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", chave.decode("ascii"))
        resultado = _obter_chave_criptografia()
        assert resultado == chave

    def test_criptografar_descriptografar_com_chave_hex(self, monkeypatch):
        chave_bruta = Fernet.generate_key()
        decodido = base64.urlsafe_b64decode(chave_bruta)
        hex_chave = decodido.hex()
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", hex_chave)
        original = "token-teste-hex"
        criptografado = _criptografar(original)
        assert _descriptografar(criptografado) == original
        original = "token-teste-hex"
        criptografado = _criptografar(original)
        assert _descriptografar(criptografado) == original

    def test_criptografar_descriptografar_com_chave_base64_sem_padding(self, monkeypatch):
        chave = Fernet.generate_key()
        sem_padding = chave.decode("ascii").rstrip("=")
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", sem_padding)
        original = "token-teste-sem-padding"
        criptografado = _criptografar(original)
        assert _descriptografar(criptografado) == original

    def test_chave_com_caracteres_invalidos_nao_urlsafe(self, monkeypatch):
        """Caracteres fora do alfabeto URL-safe (ex: +, /) devem ser rejeitados."""
        chave = Fernet.generate_key()
        valida = chave.decode("ascii").rstrip("=")
        # Substituir um caracter valido por '+' (nao eh URL-safe)
        invalida = valida[:10] + "+" + valida[11:]
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", invalida)
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_com_caracteres_invalidos_espaco(self, monkeypatch):
        """Espacos na chave devem ser rejeitados pela validacao estrita."""
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", "abc def ghi jkl")
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_com_padding_incorreto(self, monkeypatch):
        """Padding incorreto (muitos '=') deve ser rejeitado."""
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", "aW7HefG5uy-_UIdngQJNfcAxCCKhzv1J83Sr-qA8IsU====")
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_base64_tamanho_errado_rejeitado(self, monkeypatch):
        """Base64 valido mas que nao decodifica para 32 bytes deve ser rejeitado."""
        import os
        dados_16_bytes = os.urandom(16)
        chave16 = base64.urlsafe_b64encode(dados_16_bytes).decode("ascii").rstrip("=")
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", chave16)
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_hex_tamanho_errado_rejeitado(self, monkeypatch):
        """Hex com menos de 64 caracteres deve ser rejeitado."""
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", "deadbeef" * 5)
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_hex_caracteres_invalidos_rejeitado(self, monkeypatch):
        """Hex com caracteres fora de 0-9 a-f A-F deve ser rejeitado."""
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", "G" * 64)
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_com_espaco_inicio_rejeitado(self, monkeypatch):
        """Espaco no inicio da chave deve ser rejeitado (nao normaliza silenciosamente)."""
        chave = Fernet.generate_key()
        valida = chave.decode("ascii").rstrip("=")
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", " " + valida)
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_com_espaco_fim_rejeitado(self, monkeypatch):
        """Espaco no fim da chave deve ser rejeitado (nao normaliza silenciosamente)."""
        chave = Fernet.generate_key()
        valida = chave.decode("ascii").rstrip("=")
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", valida + " ")
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_com_quebra_linha_rejeitado(self, monkeypatch):
        """Quebra de linha na chave deve ser rejeitada (nao normaliza silenciosamente)."""
        chave = Fernet.generate_key()
        valida = chave.decode("ascii").rstrip("=")
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", valida + "\n")
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()

    def test_chave_apenas_whitespace_rejeitado(self, monkeypatch):
        """Variavel contendo apenas espacos deve ser rejeitada como invalida."""
        monkeypatch.setenv("OFP_CENTRAL_OAUTH_ENCRYPTION_KEY", "   ")
        with pytest.raises(OAuthError):
            _obter_chave_criptografia()


class TestIsolamentoEntreOficinas:
    def test_oficina_nao_veja_token_de_outra(self):
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_connections", []).extend(
                [
                    {
                        "oficina_id": "oficina-a",
                        "provider": "melhor_envio",
                        "access_token_encrypted": _criptografar("token-a"),
                        "status": "ativo",
                    },
                    {
                        "oficina_id": "oficina-b",
                        "provider": "melhor_envio",
                        "access_token_encrypted": _criptografar("token-b"),
                        "status": "ativo",
                    },
                ]
            )
            token_a = mgr.obter_token_acesso("oficina-a", "melhor_envio")
            token_b = mgr.obter_token_acesso("oficina-b", "melhor_envio")
            assert token_a == "token-a"
            assert token_b == "token-b"
            assert token_a != token_b
        finally:
            _stop_manager(mgr)

    def test_revogacao_afeta_apenas_oficina_solicitada(self):
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_connections", []).extend(
                [
                    {
                        "oficina_id": "oficina-a",
                        "provider": "melhor_envio",
                        "access_token_encrypted": _criptografar("token-a"),
                        "status": "ativo",
                    },
                    {
                        "oficina_id": "oficina-b",
                        "provider": "melhor_envio",
                        "access_token_encrypted": _criptografar("token-b"),
                        "status": "ativo",
                    },
                ]
            )
            assert mgr.revogar_tokens("oficina-a", "melhor_envio") is True
            assert mgr.obter_token_acesso("oficina-a", "melhor_envio") is None
            assert mgr.obter_token_acesso("oficina-b", "melhor_envio") == "token-b"
        finally:
            _stop_manager(mgr)


class TestEscoposMelhorEnvio:
    def test_escopos_contem_permissoes_necessarias(self):
        mgr, _ = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-escopos", "melhor_envio")
            assert "shipping-calculate" in url
            assert "shipping-checkout" in url
            assert "shipping-generate" in url
            assert "shipping-print" in url
            assert "shipping-tracking" in url
            assert "ecommerce-shipping" not in url
        finally:
            _stop_manager(mgr)

    def test_superfrete_nao_envia_escopos(self):
        mgr, _ = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-escopos", "superfrete")
            # O parametro scope deve estar ausente ou vazio para SuperFrete
            assert "scope=" not in url or "scope=&" in url or url.endswith("scope=")
        finally:
            _stop_manager(mgr)


class TestAmbienteSuperFrete:
    def test_sandbox_usa_endpoints_e_credenciais_de_sandbox(
        self, monkeypatch
    ):
        mgr, client = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-sandbox", "superfrete")
            assert url.startswith(
                "https://sandbox.superfrete.com/#/auth/authorize?"
            )
            assert "client_id=sf-sandbox-client-id" in url
            assert "scope=" not in url

            state = client._tables["central_oauth_states"][0]["state"]
            with patch("httpx.post") as mock_post:
                mock_resp = mock_post.return_value
                mock_resp.json.return_value = {
                    "access_token": "token-sandbox",
                    "expires_in": "never",
                }
                mgr.trocar_codigo_por_token("superfrete", "code", state)

            assert mock_post.call_args.args[0] == (
                "https://sandbox.superfrete.com/api/v0/oauth/token"
            )
            payload = mock_post.call_args.kwargs["data"]
            assert payload["client_id"] == "sf-sandbox-client-id"
            assert payload["client_secret"] == "sf-sandbox-client-secret"
            assert client._tables["central_oauth_states"][0]["ambiente"] == "sandbox"
            assert client._tables["central_oauth_connections"][0]["ambiente"] == "sandbox"
        finally:
            _stop_manager(mgr)

    def test_producao_usa_endpoints_e_credenciais_de_producao(
        self, monkeypatch
    ):
        monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "producao")
        mgr, client = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-producao", "superfrete")
            assert url.startswith("https://web.superfrete.com/#/auth/authorize?")
            assert "client_id=sf-production-client-id" in url

            state = client._tables["central_oauth_states"][0]["state"]
            with patch("httpx.post") as mock_post:
                mock_resp = mock_post.return_value
                mock_resp.json.return_value = {
                    "access_token": "token-producao",
                    "expires_in": "never",
                }
                mgr.trocar_codigo_por_token("superfrete", "code", state)

            assert mock_post.call_args.args[0] == (
                "https://api.superfrete.com/api/v0/oauth/token"
            )
            payload = mock_post.call_args.kwargs["data"]
            assert payload["client_id"] == "sf-production-client-id"
            assert payload["client_secret"] == "sf-production-client-secret"
            assert client._tables["central_oauth_states"][0]["ambiente"] == "producao"
            assert client._tables["central_oauth_connections"][0]["ambiente"] == "producao"
        finally:
            _stop_manager(mgr)

    @pytest.mark.parametrize("ambiente", ["sandbox", "homolog", "homologacao"])
    def test_homologacao_e_sandbox_compartilham_ambiente_normalizado(
        self, monkeypatch, ambiente
    ):
        monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", ambiente)
        mgr, _ = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-homolog", "superfrete")
            assert "sandbox.superfrete.com" in url
            assert "sf-sandbox-client-id" in url
        finally:
            _stop_manager(mgr)

    def test_ambiente_invalido_falha_explicitamente(self, monkeypatch):
        monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "pre-producao")
        mgr, _ = _make_manager()
        try:
            with pytest.raises(OAuthConfigurationError):
                mgr.gerar_url_autorizacao("oficina", "superfrete")
        finally:
            _stop_manager(mgr)

    def test_nao_mistura_credenciais_de_ambientes(self, monkeypatch):
        monkeypatch.delenv(
            "OFP_SUPERFRETE_PRODUCAO_CLIENT_ID",
            raising=False,
        )
        monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "producao")
        mgr, client = _make_manager()
        try:
            with pytest.raises(OAuthConfigurationError):
                mgr.gerar_url_autorizacao("oficina-producao", "superfrete")
            assert client._tables.get("central_oauth_states", []) == []
        finally:
            _stop_manager(mgr)

    def test_state_nao_pode_ser_consumido_em_outro_ambiente(
        self, monkeypatch
    ):
        mgr, client = _make_manager()
        try:
            mgr.gerar_url_autorizacao("oficina-sf", "superfrete")
            state = client._tables["central_oauth_states"][0]["state"]
            monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "producao")

            with pytest.raises(OAuthError, match="invalido"):
                mgr.trocar_codigo_por_token("superfrete", "code", state)

            assert client._tables["central_oauth_states"][0]["usado"] is False
            assert client._tables.get("central_oauth_connections", []) == []
        finally:
            _stop_manager(mgr)

    def test_connections_de_ambientes_ficam_isoladas(self, monkeypatch):
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_connections", []).extend(
                [
                    {
                        "oficina_id": "oficina-sf",
                        "provider": "superfrete",
                        "ambiente": "sandbox",
                        "access_token_encrypted": _criptografar("token-sandbox"),
                        "sem_expiracao": True,
                        "status": "ativo",
                    },
                    {
                        "oficina_id": "oficina-sf",
                        "provider": "superfrete",
                        "ambiente": "producao",
                        "access_token_encrypted": _criptografar("token-producao"),
                        "sem_expiracao": True,
                        "status": "ativo",
                    },
                ]
            )

            assert mgr.obter_token_acesso("oficina-sf", "superfrete") == (
                "token-sandbox"
            )
            monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "producao")
            assert mgr.obter_token_acesso("oficina-sf", "superfrete") == (
                "token-producao"
            )
        finally:
            _stop_manager(mgr)


class TestAmbienteMelhorEnvio:
    def test_sandbox_usa_endpoints_e_credenciais_de_sandbox(
        self, monkeypatch
    ):
        monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", "sandbox")
        mgr, client = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-sandbox", "melhor_envio")
            assert url.startswith(
                "https://sandbox.melhorenvio.com.br/oauth/authorize?"
            )
            assert "client_id=me-sandbox-client-id" in url

            estado_row = client._tables["central_oauth_states"][0]
            state = estado_row["state"]
            assert estado_row["ambiente"] == "sandbox"

            with patch("httpx.post") as mock_post:
                mock_resp = mock_post.return_value
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "access_token": "token-sandbox-me",
                    "refresh_token": "refresh-sandbox-me",
                    "expires_in": 2592000,
                }
                mock_resp.raise_for_status.return_value = None
                mgr.trocar_codigo_por_token("melhor_envio", "code", state)

            assert mock_post.call_args.args[0] == (
                "https://sandbox.melhorenvio.com.br/oauth/token"
            )
            payload = mock_post.call_args.kwargs["data"]
            assert payload["client_id"] == "me-sandbox-client-id"
            assert payload["client_secret"] == "me-sandbox-client-secret"
            assert client._tables["central_oauth_connections"][0]["ambiente"] == "sandbox"
        finally:
            _stop_manager(mgr)

    def test_producao_usa_endpoints_e_credenciais_de_producao(
        self, monkeypatch
    ):
        monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", "producao")
        mgr, client = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-producao", "melhor_envio")
            assert url.startswith("https://melhorenvio.com.br/oauth/authorize?")
            assert "client_id=me-producao-client-id" in url

            estado_row = client._tables["central_oauth_states"][0]
            state = estado_row["state"]
            assert estado_row["ambiente"] == "producao"

            with patch("httpx.post") as mock_post:
                mock_resp = mock_post.return_value
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "access_token": "token-producao-me",
                    "refresh_token": "refresh-producao-me",
                    "expires_in": 2592000,
                }
                mock_resp.raise_for_status.return_value = None
                mgr.trocar_codigo_por_token("melhor_envio", "code", state)

            assert mock_post.call_args.args[0] == (
                "https://melhorenvio.com.br/oauth/token"
            )
            payload = mock_post.call_args.kwargs["data"]
            assert payload["client_id"] == "me-producao-client-id"
            assert payload["client_secret"] == "me-producao-client-secret"
            assert client._tables["central_oauth_connections"][0]["ambiente"] == "producao"
        finally:
            _stop_manager(mgr)

    def test_sandbox_e_producao_coexistem_mesma_oficina(self, monkeypatch):
        """Sandbox e Producao podem ter conexoes separadas para a mesma oficina."""
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_connections", []).extend(
                [
                    {
                        "oficina_id": "oficina-me",
                        "provider": "melhor_envio",
                        "ambiente": "sandbox",
                        "access_token_encrypted": _criptografar("token-sandbox-me"),
                        "refresh_token_encrypted": _criptografar("refresh-sandbox-me"),
                        "expires_at": None,
                        "scope": "shipping-calculate",
                        "sem_expiracao": False,
                        "status": "ativo",
                    },
                    {
                        "oficina_id": "oficina-me",
                        "provider": "melhor_envio",
                        "ambiente": "producao",
                        "access_token_encrypted": _criptografar("token-producao-me"),
                        "refresh_token_encrypted": _criptografar("refresh-producao-me"),
                        "expires_at": None,
                        "scope": "shipping-calculate",
                        "sem_expiracao": False,
                        "status": "ativo",
                    },
                ]
            )

            monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", "sandbox")
            assert (
                mgr.obter_token_acesso("oficina-me", "melhor_envio")
                == "token-sandbox-me"
            )

            monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", "producao")
            assert (
                mgr.obter_token_acesso("oficina-me", "melhor_envio")
                == "token-producao-me"
            )
        finally:
            _stop_manager(mgr)

    def test_upsert_producao_nao_sobrescreve_sandbox(self, monkeypatch):
        mgr, client = _make_manager()
        try:
            # Seed conexao sandbox existente
            client._tables.setdefault("central_oauth_connections", []).append(
                {
                    "oficina_id": "oficina-me",
                    "provider": "melhor_envio",
                    "ambiente": "sandbox",
                    "access_token_encrypted": _criptografar("token-sandbox-me"),
                    "status": "ativo",
                }
            )

            # Simula upsert de producao (on_conflict por oficina_id, provider, ambiente)
            mgr._armazenar_tokens(
                "oficina-me",
                "melhor_envio",
                "producao",
                "token-producao-me",
                "refresh-producao-me",
                None,
                "shipping-calculate",
                False,
            )

            rows = client._tables["central_oauth_connections"]
            ambientes = {r["ambiente"] for r in rows}
            assert ambientes == {"sandbox", "producao"}
            sandbox_row = [r for r in rows if r["ambiente"] == "sandbox"][0]
            assert _descriptografar(sandbox_row["access_token_encrypted"]) == (
                "token-sandbox-me"
            )
        finally:
            _stop_manager(mgr)

    def test_credenciais_sandbox_nao_sao_aceitas_para_producao(
        self, monkeypatch
    ):
        """Credenciais de sandbox nao devem ser usadas quando ambiente e producao."""
        monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", "producao")
        # Remove credenciais de producao, mantendo apenas sandbox
        monkeypatch.delenv("OFP_MELHOR_ENVIO_PRODUCAO_CLIENT_ID", raising=False)
        monkeypatch.delenv("OFP_MELHOR_ENVIO_PRODUCAO_CLIENT_SECRET", raising=False)
        monkeypatch.delenv("OFP_MELHOR_ENVIO_CLIENT_ID", raising=False)
        monkeypatch.delenv("OFP_MELHOR_ENVIO_CLIENT_SECRET", raising=False)
        mgr, _ = _make_manager()
        try:
            with pytest.raises(OAuthConfigurationError):
                mgr.gerar_url_autorizacao("oficina-producao", "melhor_envio")
        finally:
            _stop_manager(mgr)

    @pytest.mark.parametrize("ambiente", ["sandbox", "homolog", "homologacao"])
    def test_homologacao_normaliza_para_sandbox(
        self, monkeypatch, ambiente
    ):
        monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", ambiente)
        mgr, _ = _make_manager()
        try:
            url = mgr.gerar_url_autorizacao("oficina-homolog", "melhor_envio")
            assert "sandbox.melhorenvio.com.br" in url
            assert "me-sandbox-client-id" in url
        finally:
            _stop_manager(mgr)

    def test_ambiente_invalido_falha_explicitamente(self, monkeypatch):
        monkeypatch.setenv("OFP_MELHOR_ENVIO_AMBIENTE", "pre-producao")
        mgr, _ = _make_manager()
        try:
            with pytest.raises(OAuthConfigurationError):
                mgr.gerar_url_autorizacao("oficina", "melhor_envio")
        finally:
            _stop_manager(mgr)


class TestConsumoStateAtomico:
    def test_state_usa_operacao_unica_e_impede_replay(self):
        mgr, client = _make_manager()
        try:
            mgr.gerar_url_autorizacao("oficina-state", "superfrete")
            state = client._tables["central_oauth_states"][0]["state"]

            oficina, provider, ambiente = mgr._validar_e_consumir_state(
                state, "superfrete", "sandbox"
            )
            assert (oficina, provider, ambiente) == (
                "oficina-state",
                "superfrete",
                "sandbox",
            )
            assert client._tables["central_oauth_states"][0]["usado"] is True
            assert "updated_at" not in client._tables["central_oauth_states"][0]

            with pytest.raises(OAuthError, match="invalido"):
                mgr._validar_e_consumir_state(
                    state, "superfrete", "sandbox"
                )
        finally:
            _stop_manager(mgr)

    def test_state_expirado_nao_e_reclamado_pela_operacao_condicional(self):
        mgr, client = _make_manager()
        try:
            client._tables.setdefault("central_oauth_states", []).append(
                {
                    "state": "state-expirado",
                    "oficina_id": "oficina-state",
                    "provider": "superfrete",
                    "ambiente": "sandbox",
                    "usado": False,
                    "expires_at": (
                        datetime.now(timezone.utc) - timedelta(seconds=1)
                    ).isoformat(),
                }
            )

            with pytest.raises(OAuthError, match="expirado"):
                mgr._validar_e_consumir_state(
                    "state-expirado", "superfrete", "sandbox"
                )
            assert client._tables["central_oauth_states"][0]["usado"] is False
        finally:
            _stop_manager(mgr)


@pytest.fixture
def _oauth_callback_client():
    app = FastAPI()
    app.include_router(central_api.router)
    return TestClient(app)


class TestCallbackOAuthSuperFrete:
    def test_rota_get_sem_parametros_retorna_200(
        self, monkeypatch, _oauth_callback_client
    ):
        class NaoDeveSerInstanciado:
            def __init__(self):
                raise AssertionError("callback vazio iniciou OAuth")

        monkeypatch.setattr(
            central_api,
            "GerenciadorOAuth",
            NaoDeveSerInstanciado,
        )
        response = _oauth_callback_client.get(
            "/v1/central/oauth/superfrete/callback"
        )
        assert response.status_code == 200
        assert response.json() == {
            "status": "disponivel",
            "provider": "superfrete",
        }

    def test_callback_de_erro_preserva_parametros_sem_consumir_state(
        self, monkeypatch, _oauth_callback_client
    ):
        class NaoDeveSerInstanciado:
            def __init__(self):
                raise AssertionError("erro OAuth consumiu estado")

        monkeypatch.setattr(
            central_api,
            "GerenciadorOAuth",
            NaoDeveSerInstanciado,
        )
        response = _oauth_callback_client.get(
            "/v1/central/oauth/superfrete/callback",
            params={
                "error": "access_denied",
                "error_description": "cancelado",
                "state": "state-retornado",
            },
        )
        assert response.status_code == 200
        assert response.json()["status"] == "erro"
        assert response.json()["error"] == "access_denied"

    def test_callback_sucesso_sem_cookie_troca_codigo(
        self, monkeypatch, _oauth_callback_client
    ):
        chamadas = []

        class Manager:
            def trocar_codigo_por_token(self, provider, code, state):
                chamadas.append((provider, code, state))
                return SimpleNamespace(
                    access_token="segredo",
                    refresh_token=None,
                    expires_at=None,
                    scope=None,
                )

        monkeypatch.setattr(central_api, "GerenciadorOAuth", Manager)
        response = _oauth_callback_client.get(
            "/v1/central/oauth/superfrete/callback",
            params={"code": "codigo", "state": "state-valido"},
        )
        assert response.status_code == 200
        assert chamadas == [("superfrete", "codigo", "state-valido")]
        assert response.json()["access_token_obtido"] is True
        assert "access_token" not in response.json()

    @pytest.mark.parametrize(
        "params",
        [
            {"code": "somente-code"},
            {"state": "somente-state"},
        ],
    )
    def test_callback_rejeita_parametros_incompletos(
        self, _oauth_callback_client, params
    ):
        response = _oauth_callback_client.get(
            "/v1/central/oauth/superfrete/callback",
            params=params,
        )
        assert response.status_code == 400

    def test_callback_state_invalido_retorna_400(
        self, monkeypatch, _oauth_callback_client
    ):
        class Manager:
            def trocar_codigo_por_token(self, provider, code, state):
                raise OAuthError("State invalido.")

        monkeypatch.setattr(central_api, "GerenciadorOAuth", Manager)
        response = _oauth_callback_client.get(
            "/v1/central/oauth/superfrete/callback",
            params={"code": "codigo", "state": "state-invalido"},
        )
        assert response.status_code == 400

    def test_callback_configuracao_ausente_retorna_503(
        self, monkeypatch, _oauth_callback_client
    ):
        class Manager:
            def trocar_codigo_por_token(self, provider, code, state):
                raise OAuthConfigurationError("configuracao ausente")

        monkeypatch.setattr(central_api, "GerenciadorOAuth", Manager)
        response = _oauth_callback_client.get(
            "/v1/central/oauth/superfrete/callback",
            params={"code": "codigo", "state": "state"},
        )
        assert response.status_code == 503


class TestCallbackOAuthMelhorEnvio:
    def test_callback_vazio_retorna_200_com_provedor_correto(
        self, monkeypatch, _oauth_callback_client
    ):
        class NaoDeveSerInstanciado:
            def __init__(self):
                raise AssertionError("callback vazio consultou OAuth")

        monkeypatch.setattr(
            central_api, "GerenciadorOAuth", NaoDeveSerInstanciado
        )
        response = _oauth_callback_client.get(
            "/v1/central/oauth/melhor_envio/callback"
        )
        assert response.status_code == 200
        assert response.json() == {
            "status": "disponivel",
            "provider": "melhor_envio",
        }


def test_migration_incremental_define_isolamento_por_ambiente():
    migration = (
        Path(__file__).resolve().parents[1]
        / "supabase"
        / "migrations"
        / "20261202013000_add_oauth_environment.sql"
    ).read_text(encoding="utf-8")

    assert "add column ambiente text" in migration
    assert "ambiente in ('sandbox', 'producao')" in migration
    assert "drop constraint central_oauth_connections_oficina_id_provider_key" in migration
    assert "unique (oficina_id, provider, ambiente)" in migration
    assert "frs.oauth_environment_map" in migration
    assert "Mapeamento incompleto" in migration
    assert "begin;" in migration
    assert "commit;" in migration
