# -*- coding: utf-8 -*-
"""Testes do consumidor de webhooks logísticos (FASE 4B).

Mocks da API Central; não acessam Supabase nem credenciais de produção.
"""

import json
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.webhook_consumer import (
    WebhookConsumer,
    WebhookConsumerAuthError,
    WebhookConsumerError,
    criar_consumidor,
)
from core.logistica.acesso import LicencaLogisticaInativa


class TestWebhookConsumerInstancia(unittest.TestCase):
    def test_cria_consumidor_valido(self):
        c = WebhookConsumer(
            oficina_id="oficina-1",
            instalacao_id="inst-1",
            base_url="https://api.frs.test",
            bearer_token="token-teste",
        )
        self.assertEqual(c.oficina_id, "oficina-1")
        self.assertEqual(c.instalacao_id, "inst-1")

    def test_sem_oficina_id(self):
        with self.assertRaises(WebhookConsumerError):
            WebhookConsumer(
                oficina_id="",
                instalacao_id="inst-1",
                base_url="https://api.frs.test",
                bearer_token="tok",
            )

    def test_sem_base_url(self):
        with self.assertRaises(WebhookConsumerError):
            WebhookConsumer(
                oficina_id="oficina-1",
                instalacao_id="inst-1",
                base_url="",
                bearer_token="tok",
            )


class TestWebhookConsumerAuth(unittest.TestCase):
    def test_criar_consumidor_sem_licenca(self):
        with patch(
            "core.logistica.webhook_consumer.logistica_liberada",
            return_value=False,
        ):
            with self.assertRaises(LicencaLogisticaInativa):
                criar_consumidor(
                    oficina_id="oficina-1",
                    instalacao_id="inst-1",
                    base_url="https://api.frs.test",
                    bearer_token="tok",
                )

    def test_401_vira_auth_error(self):
        c = WebhookConsumer(
            oficina_id="oficina-1",
            instalacao_id="inst-1",
            base_url="https://api.frs.test",
            bearer_token="tok",
        )
        with patch.object(c, "_post_json", side_effect=WebhookConsumerAuthError("401")):
            with self.assertRaises(WebhookConsumerAuthError):
                c.claim_evento()


class TestWebhookConsumerProcessamento(unittest.TestCase):
    def setUp(self):
        import tempfile
        import sqlite3

        self.temp_fd, self.temp_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_fd)
        self._conns = []

        def _get_conn():
            conn = sqlite3.connect(self.temp_path)
            self._conns.append(conn)
            return conn

        self.patcher = patch("config.get_db_connection", side_effect=_get_conn)
        self.patcher.start()

        from core.logistica.migration import garantir_estrutura_logistica
        garantir_estrutura_logistica()

        self.consumer = WebhookConsumer(
            oficina_id="oficina-1",
            instalacao_id="inst-1",
            base_url="https://api.frs.test",
            bearer_token="tok",
        )
        self._licenca_patcher = patch(
            "core.logistica.webhook_consumer.logistica_liberada",
            return_value=True,
        )
        self._licenca_patcher.start()
        self._exigir_patcher = patch(
            "core.logistica.webhook_consumer.exigir_licenca_logistica",
            return_value=None,
        )
        self._exigir_patcher.start()

    def tearDown(self):
        self._licenca_patcher.stop()
        self._exigir_patcher.stop()
        self.patcher.stop()
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        os.remove(self.temp_path)

    def _mock_claim(self, item=None):
        return patch.object(self.consumer, "claim_evento", return_value=item)

    def _mock_ack(self):
        return patch.object(self.consumer, "ack_evento", return_value=None)

    def test_processar_um_sem_eventos(self):
        with self._mock_claim(None):
            resultado = self.consumer.processar_um()
        self.assertIsNone(resultado)

    def test_processar_um_com_evento(self):
        item = {
            "id": "evt-1",
            "claim_id": "claim-1",
            "fencing_version": 1,
            "provider": "melhor_envio",
            "provider_operation_id": "ord-123",
            "tipo": "STATUS",
            "payload": {"data": {"status": "ENTREGUE", "tracking": "BR123"}},
        }
        with self._mock_claim(item), self._mock_ack():
            resultado = self.consumer.processar_um()
        self.assertIsNotNone(resultado)
        self.assertEqual(resultado["evento_id"], "evt-1")
        self.assertEqual(resultado["provider"], "melhor_envio")
        self.assertEqual(resultado["status"], "ENTREGUE")
        self.assertTrue(resultado["criado"])

    def test_processar_um_duplicado_nao_falha(self):
        """Evento duplicado (mesmo provider+event_id) não causa erro."""
        item = {
            "id": "evt-2",
            "claim_id": "claim-2",
            "fencing_version": 1,
            "provider": "superfrete",
            "provider_operation_id": "ord-456",
            "tipo": "STATUS",
            "payload": {"data": {"status": "CANCELADO"}},
        }
        # Primeiro processamento cria o evento.
        with patch(
            "core.logistica.webhook_consumer.registrar_evento",
            return_value=True,
        ), self._mock_claim(item), self._mock_ack():
            r1 = self.consumer.processar_um()
        self.assertTrue(r1["criado"])

        # Segundo processamento com mesmo event_id: duplicado, não falha.
        with patch(
            "core.logistica.webhook_consumer.registrar_evento",
            return_value=False,
        ), self._mock_claim(item), self._mock_ack():
            r2 = self.consumer.processar_um()
        self.assertFalse(r2["criado"])
        self.assertTrue(r2["duplicado"])

    def test_falha_processamento_nao_ack(self):
        """Se o processamento falhar, o evento não é ackado."""
        item = {
            "id": "evt-3",
            "claim_id": "claim-3",
            "fencing_version": 1,
            "provider": "melhor_envio",
            "tipo": "STATUS",
            "payload": {},
        }
        with self._mock_claim(item):
            with patch(
                "core.logistica.webhook_consumer.registrar_evento",
                side_effect=Exception("banco indisponível"),
            ):
                with self.assertRaises(WebhookConsumerError):
                    self.consumer.processar_um()

    def test_falha_ack_apos_persistencia(self):
        """Persistiu localmente, mas ACK falhou: levanta WebhookConsumerError."""
        item = {
            "id": "evt-4",
            "claim_id": "claim-4",
            "fencing_version": 1,
            "provider": "superfrete",
            "tipo": "STATUS",
            "payload": {"data": {"status": "POSTADO"}},
        }
        with self._mock_claim(item), patch(
            "core.logistica.webhook_consumer.registrar_evento", return_value=True
        ), patch.object(
            self.consumer, "ack_evento", side_effect=Exception("rede caiu")
        ):
            with self.assertRaises(WebhookConsumerError):
                self.consumer.processar_um()

    def test_mapeamento_status_externo(self):
        """Status externos são mapeados para status internos."""
        self.assertEqual(
            self.consumer._mapear_status_externo(
                "melhor_envio", "STATUS", {"data": {"status": "ENTREGUE"}}
            ),
            "ENTREGUE",
        )
        self.assertEqual(
            self.consumer._mapear_status_externo(
                "superfrete", "STATUS", {"data": {"status": "DELIVERED"}}
            ),
            "ENTREGUE",
        )
        self.assertEqual(
            self.consumer._mapear_status_externo(
                "melhor_envio", "STATUS", {"data": {"status": "DESCONHECIDO"}}
            ),
            "",
        )

    def test_processar_todos_limite(self):
        """processar_todos respeita o limite de itens."""
        chamadas = {"n": 0}

        def claim_false():
            chamadas["n"] += 1
            return None

        with patch.object(self.consumer, "claim_evento", side_effect=claim_false):
            resultados = self.consumer.processar_todos(limite=5)
        self.assertEqual(len(resultados), 0)


class TestWebhookConsumerIntegracaoLocal(unittest.TestCase):
    """Teste de integração com persistência local (SQLite temporário)."""

    def setUp(self):
        import tempfile
        import sqlite3

        self.temp_fd, self.temp_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_fd)
        self._conns = []

        def _get_conn():
            conn = sqlite3.connect(self.temp_path)
            self._conns.append(conn)
            return conn

        self.patcher = patch("config.get_db_connection", side_effect=_get_conn)
        self.patcher.start()

        # Garante estrutura de tabelas de logística.
        from core.logistica.migration import garantir_estrutura_logistica
        garantir_estrutura_logistica()

    def tearDown(self):
        self.patcher.stop()
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        os.remove(self.temp_path)

    def test_registra_evento_localmente(self):
        from core.logistica.repository import registrar_evento, listar_eventos

        criado = registrar_evento(
            provider="melhor_envio",
            event_id="evt-int-1",
            status="ENTREGUE",
            payload_json='{"data": {}}',
        )
        self.assertTrue(criado)

        # Segundo registro com mesma chave: duplicado, não cria.
        duplicado = registrar_evento(
            provider="melhor_envio",
            event_id="evt-int-1",
            status="ENTREGUE",
            payload_json='{"data": {}}',
        )
        self.assertFalse(duplicado)

        eventos = listar_eventos(processado=0)
        self.assertEqual(len(eventos), 1)
        self.assertEqual(eventos[0]["provider"], "melhor_envio")
        self.assertEqual(eventos[0]["event_id"], "evt-int-1")
