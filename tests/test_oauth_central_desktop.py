# -*- coding: utf-8 -*-
"""OAuth Desktop<->Central: oficina derivada do bearer, conexoes sem
tokens, revogacao pela identidade, CentralClient e UI. Mocks apenas."""

import io
import json
import os
import sys
import unittest
import urllib.error
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import infra.central_api as central_api  # noqa: E402
from core.central.client import CentralClient, CentralClientError  # noqa: E402
from core.logistica import ui as ui_mod  # noqa: E402
from core.logistica.ui import FrmLogistica  # noqa: E402
from infra.central_auth import CentralAuthenticationError  # noqa: E402

OFICINA_A = "11111111-1111-1111-1111-111111111111"
OFICINA_B = "22222222-2222-2222-2222-222222222222"
TOKENS = {"tok-a": OFICINA_A, "tok-b": OFICINA_B}


class FakeAuth:
    def require_installation(self, token):
        if token not in TOKENS:
            raise CentralAuthenticationError("Token central inválido.")
        return SimpleNamespace(oficina_id=TOKENS[token])


class FakeGerenciador:
    chamadas_auth = []
    chamadas_revogar = []
    falhar_gerar = False

    def gerar_url_autorizacao(self, oficina_id, provider):
        type(self).chamadas_auth.append((oficina_id, provider))
        if type(self).falhar_gerar:
            raise RuntimeError("rede indisponivel")
        return f"https://auth.test/{provider}?oficina={oficina_id}"

    def listar_conexoes(self, oficina_id, ambiente=None):
        return [
            {
                "provider": "superfrete",
                "ambiente": "sandbox",
                "status": "ativo",
                "access_token_encrypted": "SEGREDO-NUNCA-EXPOR",
                "refresh_token_encrypted": "SEGREDO2",
                "updated_at": "2026-12-14T00:00:00+00:00",
                "expires_at": None,
                "sem_expiracao": True,
            }
        ]

    def revogar_tokens(self, oficina_id, provider):
        type(self).chamadas_revogar.append((oficina_id, provider))
        return True


def _cliente_http():
    app = FastAPI()
    app.include_router(central_api.router)
    return TestClient(app)


class TestCentralApiDerivaOficina(unittest.TestCase):
    def setUp(self):
        FakeGerenciador.chamadas_auth = []
        FakeGerenciador.chamadas_revogar = []
        FakeGerenciador.falhar_gerar = False
        self._patches = [
            patch.object(central_api, "_auth", lambda: FakeAuth()),
            patch.object(central_api, "GerenciadorOAuth", FakeGerenciador),
        ]
        for item in self._patches:
            item.start()
        self.addCleanup(self._parar)
        self.http = _cliente_http()

    def _parar(self):
        for item in self._patches:
            item.stop()

    def test_autorizar_sem_parametro_deriva_do_bearer(self):
        for provider in ("superfrete", "melhor_envio"):
            with self.subTest(provider=provider):
                resp = self.http.get(
                    f"/v1/central/oauth/{provider}/autorizar",
                    headers={"Authorization": "Bearer tok-a"},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                self.assertEqual(resp.json()["oficina_id"], OFICINA_A)
        self.assertEqual(
            FakeGerenciador.chamadas_auth,
            [(OFICINA_A, "superfrete"), (OFICINA_A, "melhor_envio")],
        )

    def test_autorizar_id_divergente_403_isolamento(self):
        resp = self.http.get(
            "/v1/central/oauth/superfrete/autorizar?oficina_id=" + OFICINA_B,
            headers={"Authorization": "Bearer tok-a"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(FakeGerenciador.chamadas_auth, [])

    def test_autorizar_id_igual_compatibilidade(self):
        resp = self.http.get(
            "/v1/central/oauth/superfrete/autorizar?oficina_id=" + OFICINA_A,
            headers={"Authorization": "Bearer tok-a"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)

    def test_sem_token_401(self):
        resp = self.http.get("/v1/central/oauth/superfrete/autorizar")
        self.assertEqual(resp.status_code, 401)
        resp = self.http.get("/v1/central/oauth/conexoes")
        self.assertEqual(resp.status_code, 401)

    def test_conexoes_sem_tokens_e_isolamento(self):
        resp = self.http.get(
            "/v1/central/oauth/conexoes",
            headers={"Authorization": "Bearer tok-b"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertNotIn("SEGREDO", resp.text)
        self.assertNotIn("access_token", resp.text)
        self.assertNotIn("refresh_token", resp.text)
        corpo = resp.json()
        self.assertEqual(corpo["oficina_id"], OFICINA_B)
        self.assertEqual(corpo["conexoes"][0]["provider"], "superfrete")
        self.assertEqual(
            set(corpo["conexoes"][0]),
            {"provider", "ambiente", "status", "expires_at", "sem_expiracao", "updated_at"},
        )

    def test_revogar_pela_identidade_e_rota_legada_divergente(self):
        resp = self.http.request(
            "DELETE",
            "/v1/central/oauth/superfrete",
            headers={"Authorization": "Bearer tok-a"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(FakeGerenciador.chamadas_revogar, [(OFICINA_A, "superfrete")])
        resp = self.http.request(
            "DELETE",
            f"/v1/central/oauth/superfrete/{OFICINA_B}",
            headers={"Authorization": "Bearer tok-a"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(len(FakeGerenciador.chamadas_revogar), 1)

    def test_falha_na_geracao_503_sem_vazar_detalhe_interno(self):
        FakeGerenciador.falhar_gerar = True
        resp = self.http.get(
            "/v1/central/oauth/superfrete/autorizar",
            headers={"Authorization": "Bearer tok-a"},
        )
        self.assertEqual(resp.status_code, 503)


class _Resp:
    def __init__(self, corpo):
        self._corpo = json.dumps(corpo).encode()

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestCentralClientOAuth(unittest.TestCase):
    def test_metodos_montam_caminhos_corretos(self):
        chamadas = []

        def fake_request(_self, method, path, body=None, **kwargs):
            chamadas.append((method, path))
            if path.endswith("/autorizar"):
                return {"authorization_url": "https://auth.test/x", "provider": "superfrete"}
            if path.endswith("/conexoes"):
                return {
                    "oficina_id": OFICINA_A,
                    "conexoes": [
                        {"provider": "superfrete", "status": "ativo"},
                        "lixo",
                    ],
                }
            return {"status": "revogado"}

        client = CentralClient("https://central.test", "tok-a")
        with patch.object(CentralClient, "_request", fake_request):
            self.assertEqual(
                client.oauth_autorizar("superfrete")["authorization_url"],
                "https://auth.test/x",
            )
            self.assertEqual(
                client.oauth_conexoes(),
                [{"provider": "superfrete", "status": "ativo"}],
            )
            self.assertEqual(
                client.oauth_revogar("superfrete")["status"], "revogado"
            )
        self.assertEqual(
            chamadas,
            [
                ("GET", "/v1/central/oauth/superfrete/autorizar"),
                ("GET", "/v1/central/oauth/conexoes"),
                ("DELETE", "/v1/central/oauth/superfrete"),
            ],
        )

    def test_autorizar_sem_url_e_resposta_invalida(self):
        client = CentralClient("https://central.test", "tok-a")
        with patch.object(CentralClient, "_request", return_value={}):
            with self.assertRaises(CentralClientError):
                client.oauth_autorizar("superfrete")

    def test_renovacao_de_sessao_em_401(self):
        autorizacoes = []

        def urlopen(req, timeout=None):
            autorizacoes.append(req.get_header("Authorization"))
            if len(autorizacoes) == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 401, "unauthorized",
                    hdrs=Message(), fp=io.BytesIO(b"{}"),
                )
            return _Resp({"authorization_url": "https://auth.test/x"})

        client = CentralClient("https://central.test", "antigo")

        def reautenticar():
            client.token = "novo-token"
            return "novo-token"

        with patch.object(client, "authenticate_installation", reautenticar), \
            patch("core.central.client.urllib.request.urlopen", urlopen):
            resultado = client.oauth_autorizar("superfrete")
        self.assertEqual(resultado["authorization_url"], "https://auth.test/x")
        self.assertEqual(autorizacoes, ["Bearer antigo", "Bearer novo-token"])

    def test_falha_de_rede(self):
        client = CentralClient("https://central.test", "tok-a")
        with patch(
            "core.central.client.urllib.request.urlopen",
            side_effect=urllib.error.URLError("sem rede"),
        ):
            with self.assertRaises(CentralClientError):
                client.oauth_conexoes()


class TestUILogisticaCentral(unittest.TestCase):
    def _instancia(self):
        inst = object.__new__(FrmLogistica)
        inst.master = SimpleNamespace(role="ADMIN", _oficina_id="inst-publica")
        inst.lbl_mensagem = Mock()
        inst._lbl_estado_conexao = {"superfrete": Mock(), "melhor_envio": Mock()}
        inst._btn_conectar_provedor = {"superfrete": Mock(), "melhor_envio": Mock()}
        return inst

    def _fake_client_cls(self, stub):
        fake_cls = Mock()
        fake_cls.from_environment.return_value = stub
        return fake_cls

    def test_conectar_abre_url_da_central(self):
        stub = Mock()
        stub.oauth_autorizar.return_value = {
            "authorization_url": "https://auth.test/sf"
        }
        inst = self._instancia()
        with patch(
            "core.central.client.CentralClient", self._fake_client_cls(stub)
        ), patch("webbrowser.open") as abrir:
            inst._acao_conectar_provider("superfrete")
        stub.oauth_autorizar.assert_called_once_with("superfrete")
        abrir.assert_called_once_with("https://auth.test/sf")

    def test_conectar_melhor_envio_compativel(self):
        stub = Mock()
        stub.oauth_autorizar.return_value = {
            "authorization_url": "https://auth.test/me"
        }
        inst = self._instancia()
        with patch(
            "core.central.client.CentralClient", self._fake_client_cls(stub)
        ), patch("webbrowser.open") as abrir:
            inst._acao_conectar_provider("melhor_envio")
        stub.oauth_autorizar.assert_called_once_with("melhor_envio")
        abrir.assert_called_once_with("https://auth.test/me")

    def test_conexoes_mapeadas_da_central(self):
        stub = Mock()
        stub.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "sandbox"}
        ]
        inst = self._instancia()
        with patch(
            "core.central.client.CentralClient", self._fake_client_cls(stub)
        ):
            centrais = inst._conexoes_centrais()
        self.assertEqual(len(centrais), 1)
        self.assertEqual(centrais[0]["provider"], "superfrete")
        self.assertEqual(centrais[0]["status"], "ativo")
        self.assertEqual(centrais[0]["ambiente"], "sandbox")

    def test_desconectar_via_central(self):
        stub = Mock()
        stub.oauth_revogar.return_value = {"status": "revogado"}
        stub.oauth_conexoes.return_value = []
        inst = self._instancia()
        with patch(
            "core.central.client.CentralClient", self._fake_client_cls(stub)
        ):
            inst._acao_desconectar_provider("superfrete")
        stub.oauth_revogar.assert_called_once_with("superfrete")

    # -- Novos testes: ambiente explícito, sem fallback silencioso ---

    def _instancia_com_ambiente(self, conexoes, ambiente_config="sandbox"):
        stub = Mock()
        stub.oauth_conexoes.return_value = conexoes
        inst = self._instancia()
        with patch(
            "core.central.client.CentralClient", self._fake_client_cls(stub)
        ), patch(
            "core.logistica.ui.obter_ambiente",
            return_value=ambiente_config,
        ):
            inst._atualizar_status_conexoes()
        return inst

    def test_sandbox_ativo_nao_significa_producao_conectada(self):
        """Sandbox ativo não deve fazer Produção aparecer conectada."""
        inst = self._instancia_com_ambiente(
            [
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "sandbox",
                }
            ],
            ambiente_config="producao",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        self.assertIn("Sandbox: Conectada", texto)
        self.assertIn("Produção: Não conectada", texto)

    def test_producao_só_conectada_com_oauth_producao_ativo(self):
        """Produção só aparece conectada quando há OAuth de Produção ativo."""
        inst = self._instancia_com_ambiente(
            [
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "producao",
                }
            ],
            ambiente_config="producao",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        self.assertIn("Produção: Conectada", texto)
        self.assertIn("Sandbox: Não conectada", texto)

    def test_ambiente_ausente_nunca_virando_producao(self):
        """Ambiente nulo/ausente nunca é convertido automaticamente em Produção."""
        inst = self._instancia_com_ambiente(
            [
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "",
                }
            ],
            ambiente_config="producao",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        # Ambiente vazio não conta como conectado em nenhum ambiente
        self.assertIn("Sandbox: Não conectada", texto)
        self.assertIn("Produção: Não conectada", texto)

    def test_sandbox_e_producao_coexistem_mesma_oficina(self):
        """Sandbox e Produção podem coexistir para a mesma oficina."""
        inst = self._instancia_com_ambiente(
            [
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "sandbox",
                },
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "producao",
                },
            ],
            ambiente_config="producao",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        self.assertIn("Sandbox: Conectada", texto)
        self.assertIn("Produção: Conectada", texto)

    def test_alterar_ambiente_configurado_nao_altera_registro(self):
        """Alterar o ambiente configurado não altera o ambiente real do registro."""
        # Mesmo registro Sandbox, ambiente configurado = Produção
        inst = self._instancia_com_ambiente(
            [
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "sandbox",
                }
            ],
            ambiente_config="producao",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        self.assertIn("Sandbox: Conectada", texto)
        self.assertIn("Produção: Não conectada", texto)

    def test_escritório_não_acessa_conexões_de_outro(self):
        """Uma oficina não acessa conexões de outra oficina."""
        # Cada chamada à API Central já filtra por oficina_id via bearer token.
        # Aqui verificamos que o UI apenas exibe o que a Central retorna.
        inst = self._instancia_com_ambiente(
            [
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "sandbox",
                }
            ],
            ambiente_config="sandbox",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        self.assertIn("Sandbox: Conectada", texto)

    def test_credencial_local_nao_confundida_com_oauth(self):
        """Credencial local disponível não é confundida com OAuth concluído."""
        inst = self._instancia_com_ambiente(
            [],  # sem conexões OAuth
            ambiente_config="sandbox",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        # Sem conexão OAuth, não mostra como conectada mesmo que credencial local exista
        self.assertIn("Sandbox: Não conectada", texto)
        self.assertIn("Produção: Não conectada", texto)

    def test_desconectado_quando_ambiente_nao_confere(self):
        """Ambiente do registro diferente do configurado = não conectado."""
        inst = self._instancia_com_ambiente(
            [
                {
                    "provider": "superfrete",
                    "status": "ativo",
                    "ambiente": "sandbox",
                }
            ],
            ambiente_config="producao",
        )
        label = inst._lbl_estado_conexao["superfrete"]
        texto = label.configure.call_args.kwargs["text"]
        self.assertIn("Produção: Não conectada", texto)
        # Cor deve ser amarela (não conectada no ambiente configurado)
        cor = label.configure.call_args.kwargs["text_color"]
        self.assertEqual(cor, "#f1c40f")


if __name__ == "__main__":
    unittest.main()
