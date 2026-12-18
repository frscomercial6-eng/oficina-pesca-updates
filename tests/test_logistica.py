# -*- coding: utf-8 -*-
"""Testes de unidade e integridade para o módulo FRS Logística (Etapa 1).

Cobre:
- Migração / criação idempotente das tabelas (envios, envios_eventos, config_logistica)
- CRUD de envios (criar, ler, listar, atualizar, status, excluir)
- Eventos idempotentes (provider + event_id) e marcação de processado
- Configurações NÃO secretas (get/set/list)
- Validações de serviço (provider, status, dados)
- Isolamento: não contamina tabelas existentes (produtos, orcamentos_aguardo)
- Integridade do SQLite (PRAGMA integrity_check)
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import config

config.CAMINHO_LOG = os.path.join(tempfile.mkdtemp(prefix="log_test_"), "teste.log")

from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.repository import (
    atualizar_envio,
    atualizar_status_envio,
    criar_envio,
    definir_config,
    excluir_envio,
    listar_config,
    listar_envios,
    listar_eventos,
    marcar_evento_processado,
    obter_config,
    obter_envio,
    registrar_evento,
)
from core.logistica.service import (
    STATUS_EM_TRANSITO,
    normalizar_provider,
    serializar_payload,
    validar_dados_envio,
    validar_provider,
    validar_status,
)


class TestLogisticaModule(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self._conns = []

        self.patcher = patch("config.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            self._conns.append(conn)
            return conn

        self.mock_get_db.side_effect = _get_conn

        # Tabelas base (como no banco real) para testar isolamento.
        with _get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS produtos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS orcamentos_aguardo (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cliente TEXT,
                    status TEXT
                )
                """
            )
            conn.commit()

        garantir_estrutura_logistica()

    def tearDown(self):
        self.patcher.stop()
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        os.remove(self.temp_db_path)

    # -- Migração -----------------------------------------------------------

    def test_migracao_idempotente(self):
        garantir_estrutura_logistica()
        garantir_estrutura_logistica()

    def test_tabelas_existem(self):
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        nomes = {row[0] for row in cur.fetchall()}
        conn.close()
        self.assertIn("envios", nomes)
        self.assertIn("envios_eventos", nomes)
        self.assertIn("config_logistica", nomes)

    # -- CRUD envios --------------------------------------------------------

    def test_crud_envio(self):
        envio_id = criar_envio(
            {
                "os_id": 123,
                "provider": "superfrete",
                "transportadora": "Correios",
                "servico": "SEDEX",
                "valor_frete": 25.5,
                "peso": 0.3,
                "status_envio": "RASCUNHO",
            }
        )
        self.assertIsInstance(envio_id, int)
        self.assertGreater(envio_id, 0)

        envio = obter_envio(envio_id)
        self.assertIsNotNone(envio)
        self.assertEqual(envio["provider"], "superfrete")
        self.assertEqual(envio["os_id"], 123)
        self.assertEqual(envio["valor_frete"], 25.5)
        self.assertEqual(envio["status_envio"], "RASCUNHO")
        self.assertTrue(envio["criado_em"])

        atualizar_envio(envio_id, {"transportadora": "Jadlog", "servico": "Package"})
        atualizado = obter_envio(envio_id)
        self.assertEqual(atualizado["transportadora"], "Jadlog")
        self.assertEqual(atualizado["servico"], "Package")
        self.assertEqual(atualizado["os_id"], 123)

        atualizar_status_envio(envio_id, STATUS_EM_TRANSITO, codigo_rastreio="AA123BR")
        com_status = obter_envio(envio_id)
        self.assertEqual(com_status["status_envio"], STATUS_EM_TRANSITO)
        self.assertEqual(com_status["codigo_rastreio"], "AA123BR")

    def test_listar_e_filtrar_envios(self):
        criar_envio({"provider": "superfrete", "status_envio": "RASCUNHO", "os_id": 1})
        criar_envio({"provider": "melhor_envio", "status_envio": "POSTADO", "os_id": 1})
        criar_envio({"provider": "superfrete", "status_envio": "POSTADO", "os_id": 2})

        self.assertEqual(len(listar_envios()), 3)
        self.assertEqual(len(listar_envios(provider="superfrete")), 2)
        self.assertEqual(len(listar_envios(status_envio="POSTADO")), 2)
        self.assertEqual(len(listar_envios(os_id=1)), 2)

    def test_excluir_envio(self):
        envio_id = criar_envio({"provider": "superfrete"})
        self.assertIsNotNone(obter_envio(envio_id))
        excluir_envio(envio_id)
        self.assertIsNone(obter_envio(envio_id))

    def test_envio_sem_os(self):
        envio_id = criar_envio({"provider": "melhor_envio"})
        envio = obter_envio(envio_id)
        self.assertIsNone(envio["os_id"])

    # -- Eventos idempotentes ----------------------------------------------

    def test_evento_idempotente(self):
        primeiro = registrar_evento("superfrete", "evt-1", status="order.posted", payload_json="{}")
        duplicado = registrar_evento("superfrete", "evt-1", status="order.posted", payload_json="{}")
        self.assertTrue(primeiro)
        self.assertFalse(duplicado)
        self.assertEqual(len(listar_eventos()), 1)

    def test_evento_mesmo_id_provedores_diferentes(self):
        registrar_evento("superfrete", "evt-1")
        registrar_evento("melhor_envio", "evt-1")
        self.assertEqual(len(listar_eventos()), 2)

    def test_evento_normaliza_espacos(self):
        primeiro = registrar_evento("  superfrete  ", "  evt-1  ")
        duplicado = registrar_evento("superfrete", "evt-1")
        self.assertTrue(primeiro)
        self.assertFalse(duplicado)
        self.assertEqual(len(listar_eventos()), 1)

    def test_evento_provider_vazio_rejeitado(self):
        with self.assertRaises(ValueError):
            registrar_evento("", "evt-1")
        with self.assertRaises(ValueError):
            registrar_evento("   ", "evt-1")
        self.assertEqual(listar_eventos(), [])

    def test_evento_id_vazio_rejeitado(self):
        with self.assertRaises(ValueError):
            registrar_evento("superfrete", "")
        with self.assertRaises(ValueError):
            registrar_evento("superfrete", "   ")
        self.assertEqual(listar_eventos(), [])

    def test_integridade_nao_unique_propaga(self):
        """IntegrityError que não seja UNIQUE(provider,event_id) não é duplicidade."""

        def _fake_conn(mensagem):
            class _ConnFake:
                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def cursor(self):
                    return self

                def execute(self, *args, **kwargs):
                    raise sqlite3.IntegrityError(mensagem)

                def commit(self):
                    pass

            return _ConnFake()

        # UNIQUE em outra tabela não é duplicidade de evento.
        self.mock_get_db.side_effect = lambda: _fake_conn(
            "UNIQUE constraint failed: config_logistica.chave"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            registrar_evento("superfrete", "evt-1")

        # NOT NULL em envios_eventos também não é duplicidade.
        self.mock_get_db.side_effect = lambda: _fake_conn(
            "NOT NULL constraint failed: envios_eventos.status"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            registrar_evento("superfrete", "evt-2")

    def test_outra_restricao_unique_nao_e_duplicidade(self):
        """Índice UNIQUE adicional (fora de provider+event_id) deve propagar IntegrityError."""
        conn = self.mock_get_db()
        conn.execute(
            "CREATE UNIQUE INDEX idx_envios_eventos_status ON envios_eventos(status)"
        )
        conn.commit()
        conn.close()

        registrar_evento("superfrete", "evt-1", status="order.posted")
        with self.assertRaises(sqlite3.IntegrityError):
            registrar_evento("melhor_envio", "evt-2", status="order.posted")

    def test_marcar_evento_processado(self):
        registrar_evento("superfrete", "evt-2")
        pendentes = listar_eventos(processado=0)
        self.assertEqual(len(pendentes), 1)
        marcar_evento_processado(pendentes[0]["id"])
        self.assertEqual(len(listar_eventos(processado=0)), 0)
        self.assertEqual(len(listar_eventos(processado=1)), 1)

    # -- Configurações não secretas ----------------------------------------

    def test_config_nao_secreta(self):
        self.assertEqual(obter_config("remetente_cidade", "vazio"), "vazio")
        definir_config("remetente_cidade", "Santos")
        self.assertEqual(obter_config("remetente_cidade"), "Santos")
        definir_config("remetente_cidade", "São Paulo")
        self.assertEqual(obter_config("remetente_cidade"), "São Paulo")
        configs = listar_config()
        self.assertEqual(len(configs), 1)
        self.assertEqual(configs[0]["chave"], "remetente_cidade")

    # -- Validações de serviço ---------------------------------------------

    def test_validacoes_servico(self):
        self.assertEqual(normalizar_provider("  SuperFrete "), "superfrete")
        ok, _ = validar_provider("superfrete")
        self.assertTrue(ok)
        ok, _ = validar_provider("fedex")
        self.assertFalse(ok)
        ok, _ = validar_status("ENTREGUE")
        self.assertTrue(ok)
        ok, _ = validar_status("INEXISTENTE")
        self.assertFalse(ok)

        ok, _ = validar_dados_envio({"provider": "superfrete"})
        self.assertTrue(ok)
        ok, _ = validar_dados_envio({"provider": ""})
        self.assertFalse(ok)
        ok, _ = validar_dados_envio({"provider": "fedex"})
        self.assertFalse(ok)
        ok, _ = validar_dados_envio({"provider": "superfrete", "status_envio": "ERRADO"})
        self.assertFalse(ok)

    def test_serializar_payload(self):
        txt = serializar_payload({"b": 1, "a": 2})
        self.assertEqual(txt, '{"a": 2, "b": 1}')

    # -- Isolamento e integridade ------------------------------------------

    def test_isolamento_tabelas_existentes(self):
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(produtos)")
        colunas_produtos = [row[1].lower() for row in cur.fetchall()]
        self.assertNotIn("provider", colunas_produtos)
        self.assertNotIn("codigo_rastreio", colunas_produtos)

        cur.execute("PRAGMA table_info(orcamentos_aguardo)")
        colunas_orc = [row[1].lower() for row in cur.fetchall()]
        self.assertNotIn("provider", colunas_orc)
        self.assertNotIn("transportadora", colunas_orc)
        conn.close()

    def test_integridade_sqlite(self):
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check")
        resultado = cur.fetchone()[0]
        conn.close()
        self.assertEqual(resultado, "ok")


if __name__ == "__main__":
    unittest.main()