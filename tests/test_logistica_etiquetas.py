# -*- coding: utf-8 -*-
"""Testes de etiquetas de frete (FASE 4B).

Funções puras com mocks; não acessam provedores reais nem credenciais de produção.
"""

import os
import sys
import unittest

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.etiquetas import (
    extrair_dados_etiqueta,
    montar_resumo_etiqueta,
    preparar_payload_etiqueta_envio,
)


class TestExtrairDadosEtiqueta(unittest.TestCase):
    def test_resultado_completo(self):
        resultado = {
            "provider": "melhor_envio",
            "provider_shipment_id": "ord-123",
            "transportadora": "Correios",
            "servico": "PAC",
            "codigo_rastreio": "BR123456",
            "tracking_url": "https://label.test/ord-123",
            "valor_cotado": 25.50,
            "custo_real_transportadora": 20.00,
            "custo_confirmado_estado": "CONFIRMADO",
            "custo_confirmado_origem": "CART_INFO",
            "status_envio": "ETIQUETA_GERADA",
            "payload_json": {"raw": True},
        }
        dados = extrair_dados_etiqueta(resultado)
        self.assertEqual(dados["provider_shipment_id"], "ord-123")
        self.assertEqual(dados["codigo_rastreio"], "BR123456")
        self.assertEqual(dados["tracking_url"], "https://label.test/ord-123")
        self.assertEqual(dados["transportadora"], "Correios")
        self.assertEqual(dados["servico"], "PAC")
        self.assertEqual(dados["valor_cotado"], 25.50)
        self.assertEqual(dados["custo_real_transportadora"], 20.00)
        self.assertEqual(dados["status_envio"], "ETIQUETA_GERADA")
        self.assertTrue(dados["label_disponivel"])
        self.assertEqual(dados["raw"], {"raw": True})

    def test_resultado_sem_url(self):
        resultado = {
            "provider": "superfrete",
            "provider_shipment_id": "ord-456",
            "codigo_rastreio": "",
            "tracking_url": "",
        }
        dados = extrair_dados_etiqueta(resultado)
        self.assertEqual(dados["provider_shipment_id"], "ord-456")
        self.assertEqual(dados["codigo_rastreio"], "")
        self.assertEqual(dados["tracking_url"], "")
        self.assertFalse(dados["label_disponivel"])

    def test_resultado_vazio(self):
        dados = extrair_dados_etiqueta({})
        self.assertEqual(dados["provider_shipment_id"], "")
        self.assertEqual(dados["tracking_url"], "")
        self.assertFalse(dados["label_disponivel"])

    def test_resultado_nao_eh_dict(self):
        dados = extrair_dados_etiqueta(None)
        self.assertEqual(dados["provider_shipment_id"], "")
        self.assertFalse(dados["label_disponivel"])


class TestMontarResumoEtiqueta(unittest.TestCase):
    def test_resumo_completo(self):
        dados = {
            "provider": "melhor_envio",
            "provider_shipment_id": "ord-123",
            "transportadora": "Correios",
            "servico": "PAC",
            "codigo_rastreio": "BR123",
            "status_envio": "ETIQUETA_GERADA",
            "valor_cotado": 25.50,
            "label_disponivel": True,
            "tracking_url": "https://label.test/ord-123",
        }
        resumo = montar_resumo_etiqueta(dados)
        self.assertIn("melhor_envio", resumo)
        self.assertIn("ord-123", resumo)
        self.assertIn("Correios", resumo)
        self.assertIn("PAC", resumo)
        self.assertIn("BR123", resumo)
        self.assertIn("R$ 25.50", resumo)
        self.assertIn("https://label.test/ord-123", resumo)

    def test_resumo_sem_url(self):
        dados = {
            "provider": "superfrete",
            "provider_shipment_id": "ord-999",
            "transportadora": "JADLOG",
            "servico": "MINI_ENVIO",
            "codigo_rastreio": "",
            "status_envio": "CONTRATADO",
            "valor_cotado": 0,
            "label_disponivel": False,
        }
        resumo = montar_resumo_etiqueta(dados)
        self.assertNotIn("http", resumo)


class TestPrepararPayloadEtiquetaEnvio(unittest.TestCase):
    def test_prepara_payload(self):
        envio = {
            "provider": "melhor_envio",
            "oficina_id": "oficina-1",
            "valor_cobrado_cliente": 30.0,
        }
        resultado = {
            "provider_shipment_id": "ord-123",
            "codigo_rastreio": "BR123",
            "tracking_url": "https://label.test/ord-123",
            "transportadora": "Correios",
            "servico": "PAC",
            "valor_cotado": 25.50,
            "custo_real_transportadora": 20.00,
            "custo_estimado": 25.50,
            "custo_confirmado_estado": "CONFIRMADO",
            "custo_confirmado_origem": "CART_INFO",
            "status_envio": "ETIQUETA_GERADA",
            "payload_json": {"foo": "bar"},
        }
        payload = preparar_payload_etiqueta_envio(envio, resultado)
        self.assertEqual(payload["provider_shipment_id"], "ord-123")
        self.assertEqual(payload["codigo_rastreio"], "BR123")
        self.assertEqual(payload["tracking_url"], "https://label.test/ord-123")
        self.assertEqual(payload["label_url"], "https://label.test/ord-123")
        self.assertEqual(payload["status_envio"], "ETIQUETA_GERADA")
        self.assertEqual(payload["valor_cotado"], 25.50)
        self.assertEqual(payload["custo_real_transportadora"], 20.00)
        self.assertEqual(payload["provider"], "melhor_envio")

    def test_envio_none(self):
        payload = preparar_payload_etiqueta_envio(
            None,
            {"provider_shipment_id": "x", "codigo_rastreio": "y"},
        )
        self.assertEqual(payload["provider_shipment_id"], "x")
        self.assertEqual(payload["codigo_rastreio"], "y")
