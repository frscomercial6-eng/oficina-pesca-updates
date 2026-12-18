# -*- coding: utf-8 -*-
"""F5 Logistica: etiqueta do Melhor Envio (adapter + download/cache).

Mocks apenas. Fluxo oficial ME: cart -> checkout -> shipment/generate ->
imprimir/pdf/{id} (URL do arquivo). O download valida formato e usa cache;
tracking_url nunca e tratado como etiqueta.
"""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import core.logistica.impressao_etiqueta as imp  # noqa: E402
import core.logistica.os_integration as integracao  # noqa: E402
from core.logistica.providers.base import ErroProvedor  # noqa: E402
from core.logistica.providers.melhor_envio import MelhorEnvioProvedor  # noqa: E402

URL_ETIQUETA = "https://sandbox.melhorenvio.com.br/etiquetas/ord-1.pdf"
URL_ARQUIVO_S3 = "https://me-0047-prod.s3.amazonaws.com/etiqueta.pdf"


class FakeResp:
    def __init__(self, corpo=b"%PDF-1.4 etiqueta", ct="application/pdf"):
        self._corpo = corpo
        self.status = 200
        self.headers = Message()
        self.headers["Content-Type"] = ct

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(codigo, retry_after=None):
    cab = Message()
    if retry_after is not None:
        cab["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(
        URL_ETIQUETA, codigo, "erro", hdrs=cab, fp=io.BytesIO(b"{}")
    )


def _envio_me():
    vol = {"peso_kg": 1, "altura_cm": 10, "largura_cm": 10, "comprimento_cm": 10}
    cotacao = {
        "provider": "melhor_envio", "service_id": 5, "service_id_cotado": 5,
        "origem_cep": "20040002", "destino_cep": "01310100", "valor_segurado": 0,
        "volumes_cotados": [dict(vol)], "transportadora": "Jadlog",
        "servico": "Exp", "valor_cotado": 10,
    }
    return {
        "cotacao": cotacao, "volumes": [dict(vol)], "valor_segurado": 0,
        "remetente": {"postal_code": "20040002", "name": "Oficina"},
        "destinatario": {"postal_code": "01310100", "name": "Cliente"},
        "valor_cobrado_cliente": 12,
    }


class TestAdapterME(unittest.TestCase):
    def _criar(self, info, checkout_resp=None, geracao=None, arquivo=None):
        efeitos = [
            FakeResp(json.dumps({"id": "ord-1"}).encode()),
            FakeResp(json.dumps(checkout_resp or {"ok": True}).encode()),
            FakeResp(
                json.dumps(
                    geracao
                    or {"ord-1": {"status": True, "message": "Envio gerado com sucesso"}}
                ).encode()
            ),
            FakeResp(json.dumps(arquivo if arquivo is not None else URL_ARQUIVO_S3).encode()),
            FakeResp(json.dumps(info).encode()),
        ]
        prov = MelhorEnvioProvedor(oficina_id="oficina-a")
        with patch("core.logistica.providers.base.exigir_licenca_logistica", lambda: None), \
            patch("core.logistica.providers.melhor_envio.GerenciadorOAuth") as mock_oauth, \
            patch("urllib.request.urlopen", side_effect=efeitos) as uo:
            mock_oauth.return_value.obter_token_acesso.return_value = "tok-central-a"
            return prov.criar_etiqueta(_envio_me()), mock_oauth, uo

    def test_etiqueta_disponivel_quando_provedor_devolve_label_url(self):
        resultado, mock_oauth, uo = self._criar({
            "id": "ord-1", "status": "processing",
            "tracking_url": "https://rastreio.transportadora.com/BR1",
            "label_url": "https://cdn.melhorenvio.com.br/labels/ord-1.pdf",
            "tracking": "BR1",
        })
        mock_oauth.return_value.obter_token_acesso.assert_called_with(
            "oficina-a", "melhor_envio"
        )
        # URL do arquivo (imprimir/pdf) prevalece sobre campo do info.
        self.assertEqual(resultado["label_url"], URL_ARQUIVO_S3)
        self.assertTrue(resultado["etiqueta_disponivel"])
        self.assertTrue(resultado["etiqueta_gerada"])
        urls = [chamada.args[0].full_url for chamada in uo.call_args_list]
        self.assertTrue(any("/shipment/generate" in u for u in urls))
        self.assertTrue(any("/imprimir/pdf/ord-1" in u for u in urls))
        # tracking_url permanece o rastreio (semantica separada da etiqueta)
        self.assertEqual(resultado["tracking_url"], "https://rastreio.transportadora.com/BR1")

    def test_geracao_nao_confirmada_levanta_erro(self):
        with self.assertRaises(ErroProvedor):
            self._criar(
                {"id": "ord-1", "status": "pending"},
                geracao={"ord-1": {"status": False, "message": "erro"}},
            )

    def test_persistencia_os_grava_label_url(self):
        payload = {
            "cotacao": {"provider": "melhor_envio", "valor_cotado": 10,
                        "transportadora": "Jadlog", "servico": "Exp"},
            "volumes": [{"peso_kg": 1, "altura_cm": 10, "largura_cm": 10, "comprimento_cm": 10}],
            "valor_cobrado_cliente": 12,
        }
        resultado = {
            "provider": "melhor_envio", "provider_shipment_id": "ord-1",
            "transportadora": "Jadlog", "servico": "Exp", "codigo_rastreio": "BR1",
            "tracking_url": "https://rastreio/BR1",
            "label_url": "https://cdn.melhorenvio.com.br/labels/ord-1.pdf",
            "etiqueta_disponivel": True, "valor_cotado": 10,
            "valor_cobrado_cliente": 12, "custo_real_transportadora": 10,
            "status_envio": "CONTRATADO",
        }
        dados = integracao._dados_envio_resultado(payload, resultado, 701, "op-1")
        self.assertEqual(dados["label_url"], "https://cdn.melhorenvio.com.br/labels/ord-1.pdf")
        self.assertEqual(dados["tracking_url"], "https://rastreio/BR1")


class TestDownloadF5(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        imp._reset_diretorio_cache()
        self._env = patch.dict(
            os.environ, {"OFP_LOGISTICA_ETIQUETA_CACHE_DIR": self.tmp}
        )
        self._env.start()
        self.addCleanup(self._env.stop)
        self.addCleanup(imp._reset_diretorio_cache)

    def test_pdf_valido_e_cache(self):
        with patch("urllib.request.urlopen", return_value=FakeResp()) as uo, \
            patch("core.logistica.credentials.obter_token", return_value="tok-me"):
            arq = imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1", oficina_id="of-a")
        self.assertTrue(os.path.exists(arq["caminho"]))
        self.assertEqual(arq["formato"], "pdf")
        self.assertEqual(
            imp.caminho_etiqueta_local("melhor_envio", "ord-1"), arq["caminho"]
        )

    def test_token_central_da_oficina_no_download(self):
        with patch("urllib.request.urlopen", return_value=FakeResp()) as uo, \
            patch("infra.central_oauth.GerenciadorOAuth") as mock_oauth:
            mock_oauth.return_value.obter_token_acesso.return_value = "tok-da-oficina-a"
            imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1", oficina_id="oficina-a")
        mock_oauth.return_value.obter_token_acesso.assert_called_with(
            "oficina-a", "melhor_envio"
        )
        self.assertEqual(
            uo.call_args.args[0].get_header("Authorization"), "Bearer tok-da-oficina-a"
        )

    def test_token_revogado_sem_header_e_401_tratado(self):
        with patch("urllib.request.urlopen", side_effect=http_error(401)) as uo, \
            patch("infra.central_oauth.GerenciadorOAuth") as mock_oauth:
            mock_oauth.return_value.obter_token_acesso.return_value = None
            with self.assertRaises(imp.ErroDownloadEtiqueta) as cm:
                imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1", oficina_id="of-x")
        self.assertIn("401", str(cm.exception))
        self.assertIsNone(uo.call_args.args[0].get_header("Authorization"))
        self.assertEqual(uo.call_count, 1)  # 401 nunca repete

    def test_403_sem_retry(self):
        with patch("urllib.request.urlopen", side_effect=http_error(403)) as uo, \
            patch.object(imp, "_dormir"):
            with self.assertRaises(imp.ErroDownloadEtiqueta) as cm:
                imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1")
        self.assertIn("403", str(cm.exception))
        self.assertEqual(uo.call_count, 1)

    def test_404_etiqueta_nao_liberada_sem_retry_e_sem_arquivo(self):
        with patch("urllib.request.urlopen", side_effect=http_error(404)) as uo, \
            patch.object(imp, "_dormir"):
            with self.assertRaises(imp.ErroDownloadEtiqueta) as cm:
                imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1")
        self.assertIn("não liberada", str(cm.exception))
        self.assertEqual(uo.call_count, 1)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_429_retry_after_depois_sucesso(self):
        with patch("urllib.request.urlopen",
                   side_effect=[http_error(429, retry_after=1), FakeResp()]) as uo, \
            patch.object(imp, "_dormir") as dormir:
            arq = imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1")
        self.assertTrue(os.path.exists(arq["caminho"]))
        dormir.assert_called_once_with(1.0)
        self.assertEqual(uo.call_count, 2)

    def test_500_503_limitado_sem_persistencia(self):
        with patch("urllib.request.urlopen",
                   side_effect=[http_error(500), http_error(503), http_error(503)]) as uo, \
            patch.object(imp, "_dormir") as dormir:
            with self.assertRaises(imp.ErroDownloadEtiqueta):
                imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1")
        self.assertEqual(uo.call_count, 3)
        self.assertEqual(dormir.call_count, 2)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_dominio_nao_confiavel_sem_token(self):
        with patch("urllib.request.urlopen", return_value=FakeResp()) as uo, \
            patch("core.logistica.credentials.obter_token", return_value="tok-me"):
            imp.baixar_etiqueta(
                "https://cdn.desconhecido.test/e.pdf", "melhor_envio", "ord-9"
            )
        self.assertIsNone(uo.call_args.args[0].get_header("Authorization"))

    def test_zpl_valido(self):
        zpl = FakeResp(b"^XA^FO50,50^ADN,36,20^FDTESTE^FS^XZ", ct="text/plain")
        with patch("urllib.request.urlopen", return_value=zpl):
            arq = imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-zpl")
        self.assertEqual(arq["formato"], "zpl")

    def test_html_e_xml_rejeitados(self):
        for corpo in (b"<html>erro</html>", b"<?xml version=\"1.0\"?><erro/>"):
            with patch("urllib.request.urlopen",
                       return_value=FakeResp(corpo, ct="text/html")):
                with self.assertRaises(imp.ErroArquivoInvalido):
                    imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-html")
            self.assertEqual(os.listdir(self.tmp), [])

    def test_arquivo_vazio_e_corrompido_rejeitados(self):
        with patch("urllib.request.urlopen", return_value=FakeResp(b"")):
            with self.assertRaises(imp.ErroDownloadEtiqueta):
                imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-vazia")
        with patch("urllib.request.urlopen",
                   return_value=FakeResp(b"lixo-binario", ct="application/octet-stream")):
            with self.assertRaises(imp.ErroArquivoInvalido):
                imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-lixo")
        self.assertEqual(os.listdir(self.tmp), [])

    def test_cache_e_reimpressao_sem_nova_contratacao(self):
        with patch("urllib.request.urlopen", return_value=FakeResp()):
            arq1 = imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1")
        caminho = imp.caminho_etiqueta_local("melhor_envio", "ord-1")
        self.assertEqual(caminho, arq1["caminho"])
        with patch("urllib.request.urlopen") as uo, \
            patch("core.logistica.frete.criar_etiqueta") as criar, \
            patch("core.logistica.pdv_integration.contratar_frete_pdv") as contratar_pdv, \
            patch("core.logistica.os_integration.contratar_frete_os") as contratar_os:
            # Reimpressao usa o cache: nenhum download/contratacao novos.
            self.assertEqual(imp.caminho_etiqueta_local("melhor_envio", "ord-1"), caminho)
            uo.assert_not_called()
            criar.assert_not_called()
            contratar_pdv.assert_not_called()
            contratar_os.assert_not_called()

    def test_isolamento_cache_por_remessa(self):
        with patch("urllib.request.urlopen", return_value=FakeResp()):
            a = imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-A")
            b = imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-B")
        self.assertNotEqual(a["caminho"], b["caminho"])

    def test_recuperacao_apos_reinicializacao_simulada(self):
        with patch("urllib.request.urlopen", return_value=FakeResp()):
            arq = imp.baixar_etiqueta(URL_ETIQUETA, "melhor_envio", "ord-1")
        # Reinicializacao simulada sem reload do modulo (evita trocar a
        # identidade das classes de excecao para os demais testes): apenas
        # o ponteiro em memoria do diretorio de cache e refeito a partir
        # do ambiente; a recuperacao depende do arquivo em disco.
        imp._reset_diretorio_cache()
        self.assertEqual(
            imp.caminho_etiqueta_local("melhor_envio", "ord-1"), arq["caminho"]
        )


if __name__ == "__main__":
    unittest.main()
