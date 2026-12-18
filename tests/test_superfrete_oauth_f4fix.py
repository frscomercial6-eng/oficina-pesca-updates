# -*- coding: utf-8 -*-
"""Correcao F4: SuperFrete OAuth multi-oficina conforme doc oficial.

Autorizacao por oficina, state unico/expirado/reutilizado, callback
servidor-a-servidor, troca code->token, isolamento, ambientes separados,
token sem refresh/expiracao, 401/revogacao e ausencia de campo manual.
Somente mocks; segredos ficticios de teste.
"""

import base64
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import pytest  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import infra.central_api as central_api  # noqa: E402
import infra.central_oauth as oauth_mod  # noqa: E402
import core.logistica.ui as ui_mod  # noqa: E402
from core.logistica.ui import FrmLogistica  # noqa: E402
from infra.central_oauth import GerenciadorOAuth, OAuthError, _descriptografar  # noqa: E402

SECRET_SANDBOX = "sf-sandbox-secret-teste"
SECRET_PROD = "sf-prod-secret-teste"


class _Resp:
    def __init__(self, data):
        self.data = data


class _Table:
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
        rows = self._client._tables.setdefault(self._name, [])
        query = self._query

        def matches(row):
            for field, value in query.get("eq", []):
                actual = row.get(field)
                if field == "ambiente" and actual is None:
                    actual = "sandbox"
                if actual != value and str(actual) != str(value):
                    return False
            for field, value in query.get("gt", []):
                if field not in row or str(row.get(field)) <= str(value):
                    return False
            return True

        if "update" in query:
            updated = [r for r in rows if matches(r)]
            for row in updated:
                row.update(query["update"])
            return _Resp(updated)
        if "select" in query:
            filtered = [r for r in rows if matches(r)]
            if query.get("limit") is not None:
                filtered = filtered[: query["limit"]]
            return _Resp(filtered)
        if self._upsert_data is not None:
            campos = [c.strip() for c in str(self._on_conflict or "").split(",") if c.strip()]
            existente = next(
                (r for r in rows if campos and all(
                    str(r.get(c)) == str(self._upsert_data.get(c)) for c in campos
                )),
                None,
            )
            if existente:
                existente.update(self._upsert_data)
            else:
                rows.append(dict(self._upsert_data))
            return _Resp([self._upsert_data])
        return _Resp([])


class _Client:
    def __init__(self):
        self._tables = {}

    def table(self, name):
        return _Table(self, name)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    chave = Fernet.generate_key()
    monkeypatch.setenv(
        "OFP_CENTRAL_OAUTH_ENCRYPTION_KEY",
        base64.urlsafe_b64encode(chave).decode(),
    )
    monkeypatch.setenv("OFP_CENTRAL_OAUTH_REDIRECT_BASE", "https://central.exemplo.com")
    monkeypatch.setenv("OFP_SUPERFRETE_SANDBOX_CLIENT_ID", "sf-sandbox-id")
    monkeypatch.setenv("OFP_SUPERFRETE_SANDBOX_CLIENT_SECRET", SECRET_SANDBOX)
    monkeypatch.setenv("OFP_SUPERFRETE_PRODUCAO_CLIENT_ID", "sf-prod-id")
    monkeypatch.setenv("OFP_SUPERFRETE_PRODUCAO_CLIENT_SECRET", SECRET_PROD)
    monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "sandbox")


@pytest.fixture
def mgr(monkeypatch):
    client = _Client()
    monkeypatch.setattr(
        oauth_mod, "get_supabase_admin_client_cached", lambda: client
    )
    return GerenciadorOAuth(), client


def _seed_state(client, oficina="oficina-a", state="state-ok", ambiente="sandbox",
                usado=False, expira_em=10):
    client._tables.setdefault("central_oauth_states", []).append({
        "state": state,
        "oficina_id": oficina,
        "provider": "superfrete",
        "ambiente": ambiente,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=expira_em)).isoformat(),
        "usado": usado,
    })


class _HttpxResp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_url_autorizacao_sandbox_sem_response_type_e_sem_secret(mgr):
    gerente, _client = mgr
    url = gerente.gerar_url_autorizacao("oficina-a", "superfrete")
    assert url.startswith("https://sandbox.superfrete.com/#/auth/authorize?")
    assert "client_id=sf-sandbox-id" in url
    assert "redirect_uri=https%3A%2F%2Fcentral.exemplo.com%2Fv1%2Fcentral%2Foauth%2Fsuperfrete%2Fcallback" in url
    assert "state=" in url
    assert "response_type" not in url  # doc oficial SF: só client_id/redirect_uri/state
    assert SECRET_SANDBOX not in url


def test_url_autorizacao_producao_ambiente_separado(mgr, monkeypatch):
    monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "producao")
    gerente, _client = mgr
    url = gerente.gerar_url_autorizacao("oficina-a", "superfrete")
    assert url.startswith("https://web.superfrete.com/#/auth/authorize?")
    assert "client_id=sf-prod-id" in url
    assert SECRET_PROD not in url


def test_state_invalido_expirado_e_reutilizado(mgr):
    gerente, client = mgr
    with pytest.raises(OAuthError):
        gerente._validar_e_consumir_state("inexistente", "superfrete", "sandbox")
    _seed_state(client, state="expirado", expira_em=-5)
    with pytest.raises(OAuthError):
        gerente._validar_e_consumir_state("expirado", "superfrete", "sandbox")
    _seed_state(client, state="usado", usado=True)
    with pytest.raises(OAuthError):
        gerente._validar_e_consumir_state("usado", "superfrete", "sandbox")
    _seed_state(client, state="valido")
    oficina, prov, amb = gerente._validar_e_consumir_state("valido", "superfrete", "sandbox")
    assert (oficina, prov, amb) == ("oficina-a", "superfrete", "sandbox")
    with pytest.raises(OAuthError):  # segunda tentativa: uso único
        gerente._validar_e_consumir_state("valido", "superfrete", "sandbox")


def test_callback_servidor_a_servidor_sem_cookie(mgr, monkeypatch):
    chamadas = []

    class Manager:
        def trocar_codigo_por_token(self, provider, code, state):
            chamadas.append((provider, code, state))
            return SimpleNamespace(
                access_token="tok", refresh_token=None, expires_at=None, scope=None
            )

    monkeypatch.setattr(central_api, "GerenciadorOAuth", Manager)
    app = FastAPI()
    app.include_router(central_api.router)
    response = TestClient(app).get(
        "/v1/central/oauth/superfrete/callback",
        params={"code": "codigo-s2s", "state": "state-s2s"},
    )
    assert response.status_code == 200
    assert chamadas == [("superfrete", "codigo-s2s", "state-s2s")]
    assert "access_token" not in response.json()


def test_troca_code_token_sem_refresh_e_criptografado(mgr, monkeypatch):
    gerente, client = mgr
    _seed_state(client)
    capturado = {}

    def fake_post(url, data=None, timeout=None, headers=None, **kwargs):
        capturado["url"] = url
        capturado["data"] = data
        return _HttpxResp({
            "access_token": "token-sf-oficina-a",
            "refresh_token": "deve-ser-descartado",
            "expires_in": "never",
            "token_type": "Bearer",
        })

    monkeypatch.setattr("httpx.post", fake_post)
    token = gerente.trocar_codigo_por_token("superfrete", "code-123", "state-ok")
    assert token.sem_expiracao is True
    assert token.refresh_token is None
    assert capturado["url"] == "https://sandbox.superfrete.com/api/v0/oauth/token"
    assert capturado["data"]["grant_type"] == "authorization_code"
    assert capturado["data"]["client_secret"] == SECRET_SANDBOX
    assert capturado["data"]["client_id"] == "sf-sandbox-id"
    linhas = client._tables["central_oauth_connections"]
    assert len(linhas) == 1
    assert linhas[0]["access_token_encrypted"] != "token-sf-oficina-a"
    assert _descriptografar(linhas[0]["access_token_encrypted"]) == "token-sf-oficina-a"
    assert linhas[0]["refresh_token_encrypted"] is None
    assert SECRET_SANDBOX not in repr(linhas)


def test_isolamento_entre_oficinas_e_ambientes(mgr, monkeypatch):
    gerente, client = mgr
    for oficina, state, tok in (("oficina-a", "st-a", "TOK-A"), ("oficina-b", "st-b", "TOK-B")):
        _seed_state(client, oficina=oficina, state=state)
        monkeypatch.setattr(
            "httpx.post",
            lambda url, data=None, timeout=None, headers=None, t=tok, **kwargs: _HttpxResp(
                {"access_token": t, "expires_in": "never"}
            ),
        )
        gerente.trocar_codigo_por_token("superfrete", "code", state)
    assert gerente.obter_token_acesso("oficina-a", "superfrete") == "TOK-A"
    assert gerente.obter_token_acesso("oficina-b", "superfrete") == "TOK-B"
    monkeypatch.setenv("OFP_SUPERFRETE_AMBIENTE", "producao")
    assert gerente.obter_token_acesso("oficina-a", "superfrete") is None


def test_sem_refresh_nunca_tentado_e_401_revoga(mgr):
    gerente, client = mgr
    _seed_state(client)
    linhas_client = client
    gerente._armazenar_tokens(
        "oficina-a", "superfrete", "sandbox", "TOK", None, None, None, True
    )
    assert gerente._renovar_token_interno(
        "oficina-a", "superfrete", "sandbox", linhas_client._tables["central_oauth_connections"][0]
    ) is None
    assert gerente.marcar_invalida("oficina-a", "superfrete") is True
    assert gerente.obter_token_acesso("oficina-a", "superfrete") is None


def test_revogar_tokens(mgr):
    gerente, _client = mgr
    gerente._armazenar_tokens("oficina-a", "superfrete", "sandbox", "TOK", None, None, None, True)
    assert gerente.revogar_tokens("oficina-a", "superfrete") is True
    assert gerente.obter_token_acesso("oficina-a", "superfrete") is None


def test_ambiente_oauth_usa_config_cfg_quando_env_ausente(monkeypatch):
    monkeypatch.delenv("OFP_SUPERFRETE_AMBIENTE", raising=False)

    class Cfg:
        def get(self, secao, chave, fallback=""):
            return "producao" if (secao, chave) == ("logistica", "superfrete_ambiente") else fallback

    monkeypatch.setattr("config._ler_cfg", lambda: Cfg())
    assert oauth_mod._ambiente_provider("superfrete") == "producao"


def test_erro_na_troca_nao_vaza_client_secret(mgr, monkeypatch):
    gerente, client = mgr
    _seed_state(client)

    def falha(url, data=None, timeout=None):
        raise RuntimeError(f"boom {SECRET_SANDBOX}")

    monkeypatch.setattr("httpx.post", falha)
    with pytest.raises(Exception) as excinfo:
        gerente.trocar_codigo_por_token("superfrete", "code", "state-ok")
    assert SECRET_SANDBOX not in str(excinfo.value)


def test_ui_estado_conectada_e_botao_reconectar():
    inst = object.__new__(FrmLogistica)
    inst.master = SimpleNamespace(role="ADMIN")
    inst.lbl_mensagem = Mock()
    inst._lbl_estado_conexao = {"superfrete": Mock()}
    inst._btn_conectar_provedor = {"superfrete": Mock()}
    with patch.object(ui_mod, "credencial_disponivel", return_value=False), \
        patch("core.central.client.CentralClient") as mock_client:
        mock_client.from_environment.return_value.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "sandbox"}
        ]
        inst._atualizar_status_conexoes()
    texto = inst._lbl_estado_conexao["superfrete"].configure.call_args.kwargs["text"]
    assert "Sandbox" in texto
    texto_btn = inst._btn_conectar_provedor["superfrete"].configure.call_args.kwargs["text"]
    assert "Reconectar" in texto_btn and "SuperFrete" in texto_btn
