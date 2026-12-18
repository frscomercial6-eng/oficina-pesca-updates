# -*- coding: utf-8 -*-
"""Testes de impressao e recuperacao de etiquetas de frete (FASE 4D).

Mocks de download de arquivo; nao acessam provedores reais nem credenciais.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.impressao_etiqueta import (
    baixar_etiqueta,
    caminho_etiqueta_local,
    formatos_suportados,
    _detectar_formato,
    _diretorio_cache,
    _reset_diretorio_cache,
    ErroDownloadEtiqueta,
    ErroArquivoInvalido,
    ErroImpressaoEtiqueta,
)


class TestDetectarFormato(unittest.TestCase):
    def test_detecta_pdf(self):
        self.assertEqual(_detectar_formato(b"%PDF-1.4 conteudo"), "pdf")

    def test_detecta_zpl(self):
        self.assertEqual(_detectar_formato(b"^XA^FO50,50^BCN,100^FD123^FS^XZ"), "zpl")

    def test_detecta_png(self):
        self.assertEqual(
            _detectar_formato(b"\x89PNG\r\n\x1a\nconteudo"), "png"
        )

    def test_detecta_jpeg(self):
        self.assertEqual(_detectar_formato(b"\xff\xd8\xffconteudo"), "jpeg")

    def test_detecta_por_extensao_url(self):
        self.assertEqual(
            _detectar_formato(b"conteudo qualquer", "https://exemplo.com/etiqueta.pdf"),
            "pdf",
        )

    def test_nao_reconhecido(self):
        with self.assertRaises(ErroArquivoInvalido):
            _detectar_formato(b"conteudo invalido", "https://exemplo.com/arquivo.xyz")


class TestFormatosSuportados(unittest.TestCase):
    def test_retorna_formatos(self):
        formatos = formatos_suportados()
        self.assertIn("pdf", formatos)
        self.assertIn("zpl", formatos)
        self.assertIn("png", formatos)
        self.assertIn("jpeg", formatos)


class TestBaixarEtiqueta(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        _reset_diretorio_cache()
        self.patch_cache = patch(
            "core.logistica.impressao_etiqueta._diretorio_cache",
            return_value=self.temp_dir,
        )
        self.patch_cache.start()

    def tearDown(self):
        self.patch_cache.stop()
        for arquivo in Path(self.temp_dir).iterdir():
            try:
                arquivo.unlink()
            except OSError:
                pass

    def _mock_urlopen(self, conteudo, status=200, content_type="application/pdf"):
        mock_resp = MagicMock()
        mock_resp.status = status
        mock_resp.read.return_value = conteudo
        mock_resp.headers.get.return_value = content_type
        cm = MagicMock()
        cm.__enter__.return_value = mock_resp
        cm.__exit__.return_value = False
        return cm

    def test_baixa_pdf_com_sucesso(self):
        conteudo = b"%PDF-1.4 conteudo da etiqueta"
        with patch(
            "core.logistica.impressao_etiqueta.urllib.request.urlopen",
            return_value=self._mock_urlopen(conteudo),
        ):
            resultado = baixar_etiqueta(
                "https://provedor.com/etiqueta/123",
                "melhor_envio",
                "ord-123",
            )
        self.assertEqual(resultado["formato"], "pdf")
        self.assertEqual(resultado["provider"], "melhor_envio")
        self.assertEqual(resultado["provider_shipment_id"], "ord-123")
        self.assertGreater(resultado["tamanho"], 0)
        self.assertTrue(Path(resultado["caminho"]).exists())

    def test_baixa_zpl_com_sucesso(self):
        conteudo = b"^XA^FO50,50^BCN,100^FD123^FS^XZ"
        with patch(
            "core.logistica.impressao_etiqueta.urllib.request.urlopen",
            return_value=self._mock_urlopen(conteudo, content_type="text/plain"),
        ):
            resultado = baixar_etiqueta(
                "https://provedor.com/etiqueta/456.zpl",
                "superfrete",
                "ord-456",
            )
        self.assertEqual(resultado["formato"], "zpl")
        self.assertTrue(Path(resultado["caminho"]).exists())

    def test_url_vazia(self):
        with self.assertRaises(ErroDownloadEtiqueta):
            baixar_etiqueta("", "melhor_envio", "ord-123")

    def test_provider_vazio(self):
        with self.assertRaises(ErroDownloadEtiqueta):
            baixar_etiqueta("https://x.com/e.pdf", "", "ord-123")

    def test_shipment_id_vazio(self):
        with self.assertRaises(ErroDownloadEtiqueta):
            baixar_etiqueta("https://x.com/e.pdf", "melhor_envio", "")

    def test_arquivo_invalido(self):
        with patch(
            "core.logistica.impressao_etiqueta.urllib.request.urlopen",
            return_value=self._mock_urlopen(
                b"conteudo invalido", content_type="application/octet-stream"
            ),
        ):
            with self.assertRaises(ErroArquivoInvalido):
                baixar_etiqueta(
                    "https://x.com/arquivo.xyz", "melhor_envio", "ord-999"
                )

    def test_http_erro(self):
        mock_resp = MagicMock()
        mock_resp.code = 404
        mock_resp.read.return_value = b"not found"

        class FakeHTTPError(Exception):
            code = 404

        with patch(
            "core.logistica.impressao_etiqueta.urllib.request.urlopen",
            side_effect=Exception("HTTP 404"),
        ):
            with self.assertRaises(ErroDownloadEtiqueta):
                baixar_etiqueta(
                    "https://x.com/e.pdf", "melhor_envio", "ord-123"
                )

    def test_sem_conteudo(self):
        with patch(
            "core.logistica.impressao_etiqueta.urllib.request.urlopen",
            return_value=self._mock_urlopen(b""),
        ):
            with self.assertRaises(ErroDownloadEtiqueta):
                baixar_etiqueta(
                    "https://x.com/e.pdf", "melhor_envio", "ord-123"
                )


class TestCaminhoCache(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        _reset_diretorio_cache()
        self.patch_cache = patch(
            "core.logistica.impressao_etiqueta._diretorio_cache",
            return_value=self.temp_dir,
        )
        self.patch_cache.start()

    def tearDown(self):
        self.patch_cache.stop()
        for arquivo in Path(self.temp_dir).iterdir():
            try:
                arquivo.unlink()
            except OSError:
                pass

    def test_caminho_quando_existe(self):
        _reset_diretorio_cache()
        import core.logistica.impressao_etiqueta as ie_mod
        ie_mod._DIRETORIO_CACHE = self.temp_dir
        caminho = Path(self.temp_dir) / "etiqueta_melhor_envio_ord-123_abcd1234.pdf"
        caminho.write_bytes(b"%PDF-1.4")
        resultado = caminho_etiqueta_local("melhor_envio", "ord-123")
        self.assertEqual(resultado, str(caminho))

    def test_caminho_quando_nao_existe(self):
        resultado = caminho_etiqueta_local("melhor_envio", "ord-999")
        self.assertIsNone(resultado)

    def test_caminho_provider_vazio(self):
        self.assertIsNone(caminho_etiqueta_local("", "ord-123"))

    def test_caminho_shipment_vazio(self):
        self.assertIsNone(caminho_etiqueta_local("melhor_envio", ""))


class TestCacheVazio(unittest.TestCase):
    def test_diretorio_cache_padrao(self):
        caminho = _diretorio_cache()
        self.assertIsInstance(caminho, str)
        self.assertTrue(len(caminho) > 0)
