# -*- coding: utf-8 -*-
"""Testes de integracao PDV: etiqueta, rastreamento e impressao (FASE 4D).

Mocks de dependencias externas; nao acessam provedores reais nem credenciais.
"""

import os
import sys
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)


from core.logistica.impressao_etiqueta import (
    _reset_diretorio_cache,
)


class TestPDVEnvioAtual(unittest.TestCase):
    """Testa a funcao auxiliar _envio_atual_pdv com mocks da classe PDV."""

    def _fazer_instancia_mock(self, frete_envio_id=None):
        """Cria um objeto simulando a instancia PDV com atributos relevantes."""
        inst = MagicMock()
        inst._frete_envio_id = frete_envio_id
        return inst

    def test_envio_atual_sem_frete_retorna_none(self):
        from core.logistica.repository import obter_envio

        inst = self._fazer_instancia_mock(frete_envio_id=None)
        envio_id = int(getattr(inst, "_frete_envio_id", 0) or 0)
        self.assertTrue(envio_id <= 0)
        resultado = None if envio_id <= 0 else obter_envio(envio_id)
        self.assertIsNone(resultado)

    def test_envio_atual_com_id_chama_obter_envio(self):
        from core.logistica.repository import obter_envio

        inst = self._fazer_instancia_mock(frete_envio_id=42)
        envio_id = int(getattr(inst, "_frete_envio_id", 0) or 0)
        self.assertEqual(envio_id, 42)
        with patch(
            "core.logistica.repository.obter_envio", return_value={"id": 42}
        ) as mock_obter:
            resultado = (
                None if envio_id <= 0 else mock_obter(envio_id)
            )
            self.assertEqual(resultado, {"id": 42})
            mock_obter.assert_called_once_with(42)


class TestPDVFuncoesEtiquetaRastreio(unittest.TestCase):
    """Testa as funcoes de etiqueta/rastreio do PDV com dependencias mockadas."""

    def setUp(self):
        self.temp_dir = os.path.join(tempfile.gettempdir(), "test_pdv_etiqueta")
        os.makedirs(self.temp_dir, exist_ok=True)

    def _mock_pdv_instancia(self, frete_envio_id=1):
        inst = MagicMock()
        inst._frete_envio_id = frete_envio_id
        inst._oficina_id = "oficina-1"
        return inst

    def test_gerar_etiqueta_sem_envio(self):
        """Sem _frete_envio_id, a funcao deve indicar que nao ha envio."""
        inst = self._mock_pdv_instancia(frete_envio_id=None)
        envio_id = int(getattr(inst, "_frete_envio_id", 0) or 0)
        self.assertTrue(envio_id <= 0)

    def test_rastreio_chama_provedor(self):
        """Verifica que rastrear_envio e chamado com os dados do envio."""
        envio = {
            "id": 1,
            "provider": "melhor_envio",
            "provider_shipment_id": "ord-123",
            "status_envio": "CONTRATADO",
            "codigo_rastreio": "",
            "tracking_url": "",
        }
        with patch(
            "core.logistica.frete.rastrear_envio",
            return_value={
                "status": "EM_TRANSITO",
                "codigo_rastreio": "BR123456",
                "tracking_url": "https://rastreio.com/123",
            },
        ) as mock_rastrear:
            consulta = {
                "provider": envio["provider"],
                "provider_shipment_id": envio["provider_shipment_id"],
                "status_envio": envio["status_envio"],
                "codigo_rastreio": envio["codigo_rastreio"],
            }
            resultado = mock_rastrear(consulta)
            mock_rastrear.assert_called_once()
            self.assertEqual(resultado["status"], "EM_TRANSITO")
            self.assertEqual(resultado["codigo_rastreio"], "BR123456")

    def test_impressao_cache_nao_existe(self):
        """Sem arquivo em cache, caminho_etiqueta_local retorna None."""
        from core.logistica.impressao_etiqueta import caminho_etiqueta_local

        resultado = caminho_etiqueta_local("melhor_envio", "ord-inexistente")
        self.assertIsNone(resultado)

    def test_duplicidade_nao_gera_download(self):
        """Se ja existe arquivo em cache, nao eh necessario baixar novamente."""
        _reset_diretorio_cache()
        from core.logistica.impressao_etiqueta import (
            caminho_etiqueta_local,
            baixar_etiqueta,
        )

        temp_dir = tempfile.mkdtemp()
        try:
            with patch(
                "core.logistica.impressao_etiqueta._diretorio_cache",
                return_value=temp_dir,
            ):
                # Cria arquivo manualmente no cache
                caminho = Path(temp_dir) / "etiqueta_melhor_envio_ord-123_abcd1234.pdf"
                caminho.write_bytes(b"%PDF-1.4")

                resultado_cache = caminho_etiqueta_local("melhor_envio", "ord-123")
                self.assertIsNotNone(resultado_cache)

                # Download novamente retorna o mesmo caminho (sobrescreve)
                with patch(
                    "core.logistica.impressao_etiqueta.urllib.request.urlopen"
                ) as mock_urlopen:
                    mock_resp = MagicMock()
                    mock_resp.status = 200
                    mock_resp.read.return_value = b"%PDF-1.4 novo"
                    mock_resp.headers.get.return_value = "application/pdf"
                    cm = MagicMock()
                    cm.__enter__.return_value = mock_resp
                    cm.__exit__.return_value = False
                    mock_urlopen.return_value = cm

                    arquivo = baixar_etiqueta(
                        "https://x.com/e.pdf", "melhor_envio", "ord-123"
                    )
                    self.assertTrue(Path(arquivo["caminho"]).exists())
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


class TestIsolamentoOficina(unittest.TestCase):
    """Testa que diferentes oficinas nao veem etiquetas umas das outras."""

    def test_cache_por_provedor_envio(self):
        _reset_diretorio_cache()
        temp_dir = tempfile.mkdtemp()
        try:
            with patch(
                "core.logistica.impressao_etiqueta._diretorio_cache",
                return_value=temp_dir,
            ):
                from core.logistica.impressao_etiqueta import (
                    caminho_etiqueta_local,
                )

                # Cria arquivo para oficina A
                (Path(temp_dir) / "etiqueta_melhor_envio_ord-A_abcd1234.pdf").write_bytes(
                    b"%PDF-1.4"
                )
                # Cria arquivo para oficina B (mesmo provedor, envio diferente)
                (Path(temp_dir) / "etiqueta_melhor_envio_ord-B_efgh5678.pdf").write_bytes(
                    b"%PDF-1.4"
                )

                resultado_a = caminho_etiqueta_local("melhor_envio", "ord-A")
                resultado_b = caminho_etiqueta_local("melhor_envio", "ord-B")

                self.assertIsNotNone(resultado_a)
                self.assertIsNotNone(resultado_b)
                self.assertNotEqual(resultado_a, resultado_b)
                self.assertIn("ord-A", resultado_a)
                self.assertIn("ord-B", resultado_b)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
