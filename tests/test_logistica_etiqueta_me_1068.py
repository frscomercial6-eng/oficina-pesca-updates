# -*- coding: utf-8 -*-
"""Correcao minima 1.0.68: etiqueta ME generate->imprimir/pdf + botao
Cancelar oculto (F6 preservada). Mocks apenas; nenhuma chamada real."""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from types import SimpleNamespace
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import core.logistica.impressao_etiqueta as imp  # noqa: E402
import core.logistica.os_integration as os_int  # noqa: E402
from core.logistica import ui as ui_mod  # noqa: E402
from core.logistica.providers.base import ErroProvedor  # noqa: E402
from core.logistica.providers.melhor_envio import MelhorEnvioProvedor  # noqa: E402
from core.logistica.providers.superfrete import SuperFreteProvedor  # noqa: E402
from core.logistica.ui import FrmLogistica  # noqa: E402

URL_S3 = "https://me-0047-prod.s3.amazonaws.com/etiqueta.pdf"
INFO_ME = {
    "id": "ord-1",
    "status": "processing",
    "tracking_url": "https://rastreio.transportadora.com/BR1",
    "tracking": "BR1",
}
VOL = {"peso_kg": 1, "altura_cm": 10, "largura_cm": 10, "comprimento_cm": 10}


def _envio_me(**extra):
    envio = {
        "cotacao": {
            "provider": "melhor_envio",
            "service_id": 5,
            "service_id_cotado": 5,
            "origem_cep": "20040002",
            "destino_cep": "01310100",
            "valor_segurado": 0,
            "volumes_cotados": [dict(VOL)],
            "transportadora": "Jadlog",
            "servico": "Exp",
            "valor_cotado": 10,
        },
        "volumes": [dict(VOL)],
        "valor_segurado": 0,
        "remetente": {"postal_code": "20040002", "name": "Oficina"},
        "destinatario": {"postal_code": "01310100", "name": "Cliente"},
        "valor_cobrado_cliente": 12,
    }
    envio.update(extra)
    return envio


class SequenciaME:
    """Despacho por URL para requisitar_json mockado do adapter ME."""

    def __init__(self, geracao=None, arquivo=None, checkout=None, gerar_efeito=None):
        self.chamadas = []
        self.geracao = (
            {"ord-1": {"status": True, "message": "Envio gerado com sucesso"}}
            if geracao is None
            else geracao
        )
        self.arquivo = URL_S3 if arquivo is None else arquivo
        self.checkout = {} if checkout is None else checkout
        self.gerar_efeito = gerar_efeito

    def __call__(self, metodo, url, *args, **kwargs):
        self.chamadas.append((metodo, url, args, kwargs))
        if url.endswith("/shipment/generate") and self.gerar_efeito is not None:
            raise self.gerar_efeito
        if isinstance(self.checkout, BaseException) and url.endswith("/checkout"):
            raise self.checkout
        if url.endswith("/me/cart"):
            return {"id": "ord-1"}
        if url.endswith("/shipment/checkout"):
            return self.checkout if not isinstance(self.checkout, BaseException) else {}
        if url.endswith("/shipment/generate"):
            return self.geracao
        if "/imprimir/pdf/" in url:
            return self.arquivo
        if url.endswith("/me/cart/ord-1"):
            return dict(INFO_ME)
        raise AssertionError(f"URL inesperada: {metodo} {url}")

    @property
    def urls(self):
        return [url for _m, url, _a, _k in self.chamadas]

    def contar(self, trecho):
        return sum(1 for u in self.urls if trecho in u)


class TestFluxoEtiquetaME(unittest.TestCase):
    def _criar(self, seq, envio=None, prov=None):
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.melhor_envio.obter_token", return_value="tok"
        ), patch(
            "core.logistica.providers.melhor_envio.obter_base_url",
            return_value="https://sandbox.test",
        ), patch(
            "core.logistica.providers.melhor_envio.requisitar_json",
            side_effect=seq,
        ):
            return (prov or MelhorEnvioProvedor()).criar_etiqueta(envio or _envio_me())

    def test_fluxo_completo_generate_depois_imprimir_pdf(self):
        seq = SequenciaME()
        resultado = self._criar(seq)
        self.assertTrue(
            seq.urls[0].endswith("/api/v2/me/cart"), seq.urls
        )
        self.assertLess(
            seq.urls.index("https://sandbox.test/api/v2/me/shipment/checkout"),
            seq.urls.index("https://sandbox.test/api/v2/me/shipment/generate"),
        )
        self.assertLess(
            seq.urls.index("https://sandbox.test/api/v2/me/shipment/generate"),
            seq.urls.index("https://sandbox.test/api/v2/me/imprimir/pdf/ord-1"),
        )
        corpo_generate = seq.chamadas[2][2][1]
        self.assertEqual(corpo_generate, {"orders": ["ord-1"]})
        self.assertFalse(seq.chamadas[2][3].get("segura", True))  # 1 tentativa
        self.assertEqual(resultado["label_url"], URL_S3)
        self.assertTrue(resultado["etiqueta_disponivel"])
        self.assertTrue(resultado["etiqueta_gerada"])
        self.assertEqual(
            resultado["tracking_url"], "https://rastreio.transportadora.com/BR1"
        )
        self.assertEqual(seq.contar("/shipment/checkout"), 1)

    def test_imprimir_resposta_dict_com_url(self):
        seq = SequenciaME(arquivo={"url": URL_S3})
        resultado = self._criar(seq)
        self.assertEqual(resultado["label_url"], URL_S3)

    def test_geracao_nao_confirmada_nao_imprime_nem_recompra(self):
        for geracao in (
            {"ord-1": {"status": False, "message": "erro"}},
            {"outro": {"status": True}},
            {},
        ):
            with self.subTest(geracao=geracao):
                seq = SequenciaME(geracao=geracao)
                with self.assertRaises(ErroProvedor):
                    self._criar(seq)
                self.assertEqual(seq.contar("/imprimir/pdf/"), 0)
                self.assertEqual(seq.contar("/shipment/checkout"), 1)
                self.assertEqual(seq.contar("/shipment/generate"), 1)

    def test_timeout_na_geracao_sem_segunda_compra(self):
        seq = SequenciaME(gerar_efeito=TimeoutError("timeout"))
        with self.assertRaises(ErroProvedor) as cm:
            self._criar(seq)
        self.assertIn("timeout", str(cm.exception))
        self.assertEqual(seq.contar("/shipment/checkout"), 1)
        self.assertEqual(seq.contar("/shipment/generate"), 1)
        self.assertEqual(seq.contar("/imprimir/pdf/"), 0)

    def test_timeout_no_checkout_nao_tenta_geracao(self):
        seq = SequenciaME(checkout=TimeoutError("timeout checkout"))
        with self.assertRaises(ErroProvedor):
            self._criar(seq)
        self.assertEqual(seq.contar("/shipment/checkout"), 1)
        self.assertEqual(seq.contar("/shipment/generate"), 0)

    def test_imprimir_resposta_invalida_sem_consulta_final(self):
        for arquivo in ("", {}, {"sem_url": 1}, "http://inseguro.test/e.pdf", 123):
            with self.subTest(arquivo=arquivo):
                seq = SequenciaME(arquivo=arquivo)
                with self.assertRaises(ErroProvedor):
                    self._criar(seq)
                self.assertEqual(seq.contar("/me/cart/ord-1"), 0)

    def test_checkpoints_seguem_fluxo_oficial(self):
        etapas = []
        seq = SequenciaME()
        self._criar(
            seq,
            envio=_envio_me(
                _registrar_checkpoint=lambda etapa, dados: etapas.append(etapa)
            ),
        )
        self.assertEqual(
            etapas,
            [
                "CARRINHO_CRIADO",
                "CHECKOUT_INICIADO",
                "CHECKOUT_CONFIRMADO",
                "IMPRESSAO_INICIADA",
                "IMPRESSAO_CONFIRMADA",
                "CONSULTA_INICIADA",
            ],
        )

    def test_isolamento_por_oficina(self):
        class FakeResp:
            def __init__(self, corpo):
                self._corpo = (
                    json.dumps(corpo).encode()
                    if isinstance(corpo, (dict, str))
                    else corpo
                )
                self.status = 200
                self.headers = Message()
                self.headers["Content-Type"] = "application/json"

            def read(self):
                return self._corpo

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        atribuicoes = []

        class OAuthStub:
            def obter_token_acesso(self, oficina_id, provider):
                atribuicoes.append((oficina_id, provider))
                return f"tok-{oficina_id}"

        efeitos = [
            {"id": "ord-1"},
            {},
            {"ord-1": {"status": True}},
            URL_S3,
            dict(INFO_ME),
        ] * 2
        capturas = []

        def urlopen(req, timeout=None):
            capturas.append(req)
            return FakeResp(efeitos.pop(0))

        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.melhor_envio.GerenciadorOAuth",
            return_value=OAuthStub(),
        ), patch("urllib.request.urlopen", urlopen):
            for oficina in ("oficina-a", "oficina-b"):
                resultado = MelhorEnvioProvedor(
                    oficina_id=oficina
                ).criar_etiqueta(_envio_me())
                self.assertEqual(resultado["label_url"], URL_S3)
        self.assertEqual(
            atribuicoes,
            [("oficina-a", "melhor_envio"), ("oficina-b", "melhor_envio")],
        )
        headers_a = capturas[2].get_header("Authorization")
        headers_b = capturas[7].get_header("Authorization")
        self.assertEqual(headers_a, "Bearer tok-oficina-a")
        self.assertEqual(headers_b, "Bearer tok-oficina-b")


class TestPersistenciaCacheReimpressao(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        imp._reset_diretorio_cache()
        self._env = patch.dict(
            os.environ, {"OFP_LOGISTICA_ETIQUETA_CACHE_DIR": self.tmp}
        )
        self._env.start()
        self.addCleanup(self._env.stop)
        self.addCleanup(imp._reset_diretorio_cache)

    def test_persistencia_os_e_download_cache_sem_recontratar(self):
        payload = {
            "cotacao": {
                "provider": "melhor_envio",
                "valor_cotado": 10,
                "transportadora": "Jadlog",
                "servico": "Exp",
            },
            "volumes": [dict(VOL)],
            "valor_cobrado_cliente": 12,
        }
        resultado = {
            "provider": "melhor_envio",
            "provider_shipment_id": "ord-1",
            "transportadora": "Jadlog",
            "servico": "Exp",
            "codigo_rastreio": "BR1",
            "tracking_url": INFO_ME["tracking_url"],
            "label_url": URL_S3,
            "etiqueta_disponivel": True,
            "etiqueta_gerada": True,
            "valor_cotado": 10,
            "valor_cobrado_cliente": 12,
            "custo_real_transportadora": 10,
            "status_envio": "CONTRATADO",
        }
        dados = os_int._dados_envio_resultado(payload, resultado, 701, "op-1")
        self.assertEqual(dados["label_url"], URL_S3)

        class FakeResp:
            status = 200
            headers = Message()
            headers["Content-Type"] = "application/pdf"

            def read(self):
                return b"%PDF-1.4 etiqueta"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        FakeResp.headers["Content-Type"] = "application/pdf"
        with patch("urllib.request.urlopen", return_value=FakeResp()) as uo:
            arq = imp.baixar_etiqueta(URL_S3, "melhor_envio", "ord-1")
            self.assertEqual(arq["formato"], "pdf")
            # Reimpressao: cache local, nenhuma chamada nova.
            self.assertEqual(
                imp.caminho_etiqueta_local("melhor_envio", "ord-1"), arq["caminho"]
            )
            self.assertEqual(uo.call_count, 1)

    def test_arquivo_corrompido_rejeitado_sem_cache(self):
        class FakeLixo:
            status = 200
            headers = Message()
            headers["Content-Type"] = "application/octet-stream"

            def read(self):
                return b"lixo-binario"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with patch("urllib.request.urlopen", return_value=FakeLixo()):
            with self.assertRaises(imp.ErroArquivoInvalido):
                imp.baixar_etiqueta(URL_S3, "melhor_envio", "ord-lixo")
        self.assertIsNone(imp.caminho_etiqueta_local("melhor_envio", "ord-lixo"))


class TestSuperFretePreservado(unittest.TestCase):
    def test_fluxo_sf_tag_print_intacto(self):
        chamadas = []

        def requisitar(metodo, url, *args, **kwargs):
            chamadas.append(url)
            if url.endswith("/cart"):
                return {"id": "sf-1"}
            if url.endswith("/checkout"):
                return {}
            if url.endswith("/tag/print"):
                return {"url": "https://label.test/sf.pdf"}
            return {"status": "released", "tracking": "BR2"}

        envio = {
            "cotacao": {
                "service_id": 2,
                "provider": "superfrete",
                "origem_cep": "07000000",
                "destino_cep": "12345678",
                "valor_segurado": 0,
                "volumes_cotados": [dict(VOL)],
            },
            "volumes": [dict(VOL)],
            "remetente": {"postal_code": "07000000"},
            "destinatario": {"postal_code": "12345678"},
            "valor_cobrado_cliente": 35,
        }
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.superfrete.obter_token", return_value="tok"
        ), patch(
            "core.logistica.providers.superfrete.obter_base_url",
            return_value="https://sandbox.test",
        ), patch(
            "core.logistica.providers.superfrete.requisitar_json",
            side_effect=requisitar,
        ):
            resultado = SuperFreteProvedor().criar_etiqueta(envio)
        self.assertEqual(resultado["label_url"], "https://label.test/sf.pdf")
        self.assertTrue(resultado["etiqueta_disponivel"])
        self.assertEqual(chamadas[-2], "https://sandbox.test/api/v0/tag/print")


class TestBotaoCancelarOculto(unittest.TestCase):
    def test_botao_oculto_mas_f6_preservada(self):
        self.assertFalse(ui_mod._EXIBIR_CANCELAMENTO_EXTERNO)
        self.assertTrue(callable(getattr(FrmLogistica, "_acao_cancelar_envio", None)))
        self.assertTrue(callable(os_int.cancelar_envio_os))
        self.assertIs(ui_mod.cancelar_envio_os, os_int.cancelar_envio_os)
        self.assertTrue(callable(ui_mod.envio_pode_cancelar))


if __name__ == "__main__":
    unittest.main()
