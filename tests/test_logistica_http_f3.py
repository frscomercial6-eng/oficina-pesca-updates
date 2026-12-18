# -*- coding: utf-8 -*-
"""F3 Logistica: resiliencia HTTP (401/429/backoff), politica de retry por
operacao, download autenticado seguro e pendente de conciliacao.
Somente mocks; nenhuma chamada externa.
"""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import pytest  # noqa: E402

import config  # noqa: E402
import core.logistica.impressao_etiqueta as imp  # noqa: E402
import core.logistica.os_integration as integracao  # noqa: E402
from core.logistica import migration as log_migration  # noqa: E402
from core.logistica.providers import http as http_mod  # noqa: E402
from core.logistica.providers.base import ErroProvedor  # noqa: E402
from core.logistica.providers.http import requisitar_json  # noqa: E402
from core.logistica.providers.melhor_envio import MelhorEnvioProvedor  # noqa: E402
from core.logistica.providers.superfrete import SuperFreteProvedor  # noqa: E402
from core.logistica.service import OPERACAO_PENDENTE_CONCILIACAO  # noqa: E402

URL = "https://sandbox.superfrete.com/api/v0/order/info/1"
SEGREDO = "token-super-secreto-123"


class FakeResp:
    def __init__(self, corpo=b'{"ok": true}', status=200, content_type="application/json"):
        self._corpo = corpo
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = content_type

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(codigo, corpo=b'{"message": "erro"}', retry_after=None):
    cab = Message()
    if retry_after is not None:
        cab["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(URL, codigo, "erro", hdrs=cab, fp=io.BytesIO(corpo))


def urls_chamadas(mock_urlopen):
    return [c.args[0].full_url for c in mock_urlopen.call_args_list]


class TestHTTP(unittest.TestCase):
    def test_1_get_bem_sucedido(self):
        with patch("urllib.request.urlopen", return_value=FakeResp()) as uo, \
            patch.object(http_mod, "_dormir") as dormir:
            r = requisitar_json("GET", URL, SEGREDO)
        self.assertEqual(r, {"ok": True})
        self.assertEqual(uo.call_count, 1)
        dormir.assert_not_called()

    def test_2_get_falha_temporaria_e_recupera(self):
        efeitos = [http_error(503), FakeResp(b'{"ok": 1}')]
        with patch("urllib.request.urlopen", side_effect=efeitos) as uo, \
            patch.object(http_mod, "_dormir") as dormir:
            r = requisitar_json("GET", URL, SEGREDO, provider="superfrete")
        self.assertEqual(r, {"ok": 1})
        self.assertEqual(uo.call_count, 2)
        dormir.assert_called_once()

    def test_4_429_com_retry_after(self):
        efeitos = [http_error(429, retry_after=2), FakeResp(b'{"ok": 2}')]
        with patch("urllib.request.urlopen", side_effect=efeitos) as uo, \
            patch.object(http_mod, "_dormir") as dormir:
            r = requisitar_json("GET", URL, SEGREDO, provider="superfrete", oficina_id="of-1")
        self.assertEqual(r, {"ok": 2})
        dormir.assert_called_once_with(2.0)
        self.assertEqual(uo.call_count, 2)

    def test_5_backoff_limitado(self):
        with patch("urllib.request.urlopen", side_effect=http_error(503)) as uo, \
            patch.object(http_mod, "_dormir") as dormir:
            with self.assertRaises(ErroProvedor) as cm:
                requisitar_json("GET", URL, SEGREDO)
        self.assertEqual(cm.exception.status, 503)
        self.assertEqual(uo.call_count, 3)  # máximo de tentativas seguras
        esperas = [c.args[0] for c in dormir.call_args_list]
        self.assertEqual(esperas, [0.5, 1.0])
        self.assertLessEqual(sum(esperas), http_mod._ESPERA_TOTAL_MAX_S)

    def test_6_timeout_get_recupera_e_timeout_post_nao_repete(self):
        efeitos = [TimeoutError("t"), FakeResp(b'{"ok": 3}')]
        with patch("urllib.request.urlopen", side_effect=efeitos) as uo, \
            patch.object(http_mod, "_dormir"):
            r = requisitar_json("GET", URL, SEGREDO)
        self.assertEqual(r, {"ok": 3})
        self.assertEqual(uo.call_count, 2)

        with patch("urllib.request.urlopen", side_effect=TimeoutError("t")) as uo2, \
            patch.object(http_mod, "_dormir") as dormir2:
            with self.assertRaises(ErroProvedor):
                requisitar_json("POST", URL, SEGREDO, {"orders": [1]}, segura=False)
        self.assertEqual(uo2.call_count, 1)  # compra/checkout: nunca repetir
        dormir2.assert_not_called()

    def test_7_falha_conexao_post_cotacao_segura_repete_limitado(self):
        efeitos = [urllib.error.URLError("queda"), FakeResp(b'{"ok": 4}')]
        with patch("urllib.request.urlopen", side_effect=efeitos) as uo, \
            patch.object(http_mod, "_dormir"):
            r = requisitar_json("POST", URL, SEGREDO, {"x": 1}, segura=True)
        self.assertEqual(r, {"ok": 4})
        self.assertEqual(uo.call_count, 2)

    def test_3_401_central_invalida_sem_vazar_token(self):
        with patch("urllib.request.urlopen", side_effect=http_error(401)) as uo, \
            patch.object(http_mod, "_dormir") as dormir, \
            patch("infra.central_oauth.GerenciadorOAuth") as mock_oauth:
            mock_oauth.return_value.marcar_invalida.return_value = True
            with self.assertRaises(ErroProvedor) as cm:
                requisitar_json("GET", URL, SEGREDO, provider="superfrete", oficina_id="of-1")
        mock_oauth.return_value.marcar_invalida.assert_called_once_with("of-1", "superfrete")
        self.assertEqual(cm.exception.status, 401)
        self.assertEqual(uo.call_count, 1)  # 401 nunca é repetido
        dormir.assert_not_called()
        self.assertNotIn(SEGREDO, str(cm.exception))
        self.assertIn("Reconecte", str(cm.exception))

    def test_3b_401_local_nao_toca_central(self):
        with patch("urllib.request.urlopen", side_effect=http_error(401)), \
            patch("infra.central_oauth.GerenciadorOAuth") as mock_oauth:
            with self.assertRaises(ErroProvedor):
                requisitar_json("GET", URL, SEGREDO, provider="superfrete", oficina_id="")
        mock_oauth.return_value.marcar_invalida.assert_not_called()


class TestProvedores(unittest.TestCase):
    def _licenca(self):
        return patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        )

    def test_8_e_9_checkout_sem_repeticao_superfrete_cotar_recupera(self):
        # Cotação SuperFrete (segura): 429 -> sucesso na 2ª tentativa.
        corpo_ok = json.dumps([{
            "id": 1, "price": 10.5, "name": "PAC", "has_error": False,
            "company": {"name": "Correios"}, "delivery_time": 4, "packages": [],
        }]).encode()
        efeitos = [http_error(429, retry_after=1), FakeResp(corpo_ok)]
        prov = SuperFreteProvedor()
        with self._licenca(), \
            patch("core.logistica.providers.superfrete.obter_token", return_value="tok"), \
            patch("urllib.request.urlopen", side_effect=efeitos) as uo, \
            patch.object(http_mod, "_dormir"):
            cotacoes = prov.cotar({
                "origem_cep": "20040002", "destino_cep": "01310100",
                "volumes": [{"peso_kg": 1, "altura_cm": 10, "largura_cm": 10, "comprimento_cm": 10}],
                "valor_segurado": 0,
            })
        self.assertEqual(len(cotacoes), 1)
        self.assertEqual(uo.call_count, 2)

    def test_9_checkout_melhor_envio_timeout_nao_repete(self):
        vol = {"peso_kg": 1, "altura_cm": 10, "largura_cm": 10, "comprimento_cm": 10}
        cotacao = {
            "provider": "melhor_envio", "service_id": 5, "service_id_cotado": 5,
            "origem_cep": "20040002", "destino_cep": "01310100",
            "valor_segurado": 0, "volumes_cotados": [dict(vol)],
            "transportadora": "Jadlog", "servico": "Exp", "valor_cotado": 10,
        }
        envio = {
            "cotacao": cotacao, "volumes": [dict(vol)], "valor_segurado": 0,
            "remetente": {"postal_code": "20040002", "name": "Oficina"},
            "destinatario": {"postal_code": "01310100", "name": "Cliente"},
            "valor_cobrado_cliente": 12,
        }
        efeitos = [FakeResp(b'{"id": "ord-1"}'), TimeoutError("timeout no checkout")]
        prov = MelhorEnvioProvedor()
        with self._licenca(), \
            patch("core.logistica.providers.melhor_envio.obter_token", return_value="tok"), \
            patch("urllib.request.urlopen", side_effect=efeitos) as uo, \
            patch.object(http_mod, "_dormir") as dormir:
            with self.assertRaises(ErroProvedor):
                prov.criar_etiqueta(envio)
        urls = urls_chamadas(uo)
        self.assertEqual(len(urls), 2)  # cart 1x + checkout 1x, sem repetição
        self.assertIn("/cart", urls[0])
        self.assertIn("checkout", urls[1])
        dormir.assert_not_called()


class TestDownload(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp()
        imp._reset_diretorio_cache()
        self._patch_cache = patch.object(imp, "_diretorio_cache", return_value=self.temp)
        self._patch_cache.start()
        self.addCleanup(self._patch_cache.stop)

    def _fake(self, corpo=b"%PDF-1.4 conteudo", status=200, ct="application/pdf"):
        return FakeResp(corpo=corpo, status=status, content_type=ct)

    def test_11_download_com_authorization_host_confiavel(self):
        with patch("urllib.request.urlopen", return_value=self._fake()) as uo, \
            patch("core.logistica.credentials.obter_token", return_value="tok-me"):
            arq = imp.baixar_etiqueta(
                "https://sandbox.melhorenvio.com.br/etiqueta.pdf", "melhor_envio", "ord-1"
            )
        req = uo.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"), "Bearer tok-me")
        self.assertTrue(os.path.exists(arq["caminho"]))

    def test_12_download_sem_authorization_quando_nao_exigido(self):
        with patch("urllib.request.urlopen", return_value=self._fake()) as uo, \
            patch("core.logistica.credentials.obter_token", return_value="tok-me"):
            imp.baixar_etiqueta("https://cdn.exemplo.com/e.pdf", "melhor_envio", "ord-2")
        req = uo.call_args.args[0]
        self.assertIsNone(req.get_header("Authorization"))

    def test_13_bloqueia_token_dominio_nao_confiavel_e_http(self):
        with patch("urllib.request.urlopen", return_value=self._fake()) as uo, \
            patch("core.logistica.credentials.obter_token", return_value="tok-me"):
            imp.baixar_etiqueta("https://melhorenvio.com.br.evil.com/e.pdf", "melhor_envio", "ord-3")
        self.assertIsNone(uo.call_args.args[0].get_header("Authorization"))

        with patch("urllib.request.urlopen", return_value=self._fake()) as uo2:
            imp.baixar_etiqueta("http://sandbox.melhorenvio.com.br/e.pdf", "melhor_envio", "ord-4")
        self.assertIsNone(uo2.call_args.args[0].get_header("Authorization"))

    def test_14_rejeita_html(self):
        with patch("urllib.request.urlopen",
                   return_value=self._fake(b"<html><body>erro</body></html>", ct="text/html")):
            with self.assertRaises(imp.ErroArquivoInvalido):
                imp.baixar_etiqueta("https://sandbox.melhorenvio.com.br/e.pdf",
                                    "melhor_envio", "ord-5")
        self.assertEqual(os.listdir(self.temp), [])  # nada salvo como etiqueta

    def test_15_cache_preservado_apos_falha_de_download(self):
        with patch("urllib.request.urlopen", return_value=self._fake()):
            arq = imp.baixar_etiqueta(
                "https://sandbox.melhorenvio.com.br/e.pdf", "melhor_envio", "ord-6"
            )
        caminho = imp.caminho_etiqueta_local("melhor_envio", "ord-6")
        self.assertEqual(caminho, arq["caminho"])  # reimpressão via cache
        with patch("urllib.request.urlopen", side_effect=TimeoutError("caiu")):
            with self.assertRaises(Exception):
                imp.baixar_etiqueta("https://sandbox.melhorenvio.com.br/e.pdf",
                                    "melhor_envio", "ord-6")
        self.assertTrue(os.path.exists(caminho))  # cache intacto

    def test_download_401_mensagem_sem_token(self):
        erro = urllib.error.HTTPError(
            "https://sandbox.melhorenvio.com.br/e.pdf", 401, "x",
            hdrs=Message(), fp=io.BytesIO(b"{}"),
        )
        with patch("urllib.request.urlopen", side_effect=erro), \
            patch("core.logistica.credentials.obter_token", return_value="tok-me"):
            with self.assertRaises(imp.ErroDownloadEtiqueta) as cm:
                imp.baixar_etiqueta("https://sandbox.melhorenvio.com.br/e.pdf",
                                    "melhor_envio", "ord-7")
        self.assertIn("401", str(cm.exception))
        self.assertNotIn("tok-me", str(cm.exception))


@pytest.fixture
def banco_f3(monkeypatch, tmp_path):
    caminho = tmp_path / "oficina-f3.db"

    def abrir():
        conn = sqlite3.connect(caminho)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    monkeypatch.setattr(config, "get_db_connection", abrir)
    monkeypatch.setattr(
        config, "obter_status_acesso_centralizado",
        lambda: {"licenca_ativa": True, "bloqueada": False, "tipo": "MENSAL"},
    )
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda _r: True)
    import core.logistica.acesso as log_acesso

    monkeypatch.setattr(log_acesso, "pode_acessar_logistica", lambda _r: True)
    with abrir() as conn:
        conn.execute(
            """CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
                status TEXT, status_entrega TEXT, valor_total REAL,
                sinal REAL DEFAULT 0, saldo REAL DEFAULT 0, data TEXT,
                data_finalizacao TEXT, data_entrega TEXT, itens_detalhes TEXT,
                dados_adicionais TEXT)"""
        )
        conn.execute(
            """CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT)"""
        )
        conn.execute("CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)")
        equipamentos = [{
            "equipamento": "CARRETILHA", "defeito": "TRAVA",
            "itens": [["SERVIÇO", "1", "100.0", "100.0", "ATIVO"]],
            "opcional": 0, "frete": 0, "desconto": 0, "prazo": "7 dias", "obs": "",
        }]
        adicionais = {"cliente_endereco": "Rua Teste, 10 - CEP 12345-678",
                      "equipamentos": equipamentos}
        conn.execute(
            """INSERT INTO orcamentos_aguardo (
                id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                resumo_equipamento_defeito, status, valor_total, data,
                itens_detalhes, dados_adicionais)
               VALUES (701, 'CLIENTE', '11999999999', 'CARRETILHA', 'TRAVA',
                       'CARRETILHA - TRAVA', 'APROVADO', 100, '01/12/2026', ?, ?)""",
            (json.dumps(equipamentos[0]["itens"]), json.dumps(adicionais)),
        )
        conn.commit()
    log_migration.garantir_estrutura_logistica()
    return caminho


def test_10_timeout_na_compra_gera_pendente_conciliacao(banco_f3):
    cotacao = {
        "provider": "superfrete", "provider_quote_id": "q1",
        "transportadora": "T", "servico": "SEDEX", "valor_cotado": 25.5,
        "prazo_dias": 3, "service_id": 1,
    }
    dados_envio = {
        "volumes": [{"peso_kg": 0.5, "altura_cm": 10, "largura_cm": 20, "comprimento_cm": 30}],
        "remetente": {"name": "Oficina", "postal_code": "07000-000"},
        "destinatario": {"name": "Cliente", "postal_code": "12345-678"},
        "valor_segurado": 100,
    }
    contratador = Mock(side_effect=ErroProvedor("Falha de rede com o provedor: timeout"))
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            701, "ADMIN", "equip-0", cotacao, dados_envio, 30, contratador=contratador
        )
    contratador.assert_called_once()  # resultado incerto: nunca repetir a compra
    with sqlite3.connect(banco_f3) as conn:
        estados = [r[0] for r in conn.execute(
            "SELECT state FROM operacoes_logisticas WHERE source_id = 701"
        )]
    assert OPERACAO_PENDENTE_CONCILIACAO in estados


if __name__ == "__main__":
    unittest.main()
