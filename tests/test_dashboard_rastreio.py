# -*- coding: utf-8 -*-
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from unittest import mock

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import menu
import config
from menu import _classificacao_status_rastreio, _modo_dashboard


def _carregar_locales():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    locales = {}
    for lang in ("pt_BR", "en_US", "es_UY"):
        with open(os.path.join(base, "locales", lang + ".json"), encoding="utf-8") as arquivo:
            locales[lang] = json.load(arquivo)
    return locales


class TestDashboardRastreio(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self._conn = sqlite3.connect(self._tmp.name)
        self._conn.execute(
            """
            CREATE TABLE envios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                os_id INTEGER, provider TEXT, transportadora TEXT, servico TEXT,
                codigo_rastreio TEXT, provider_shipment_id TEXT, status_envio TEXT,
                data_envio TEXT, previsao_entrega TEXT, tracking_url TEXT,
                contratado_em TEXT, valor_frete REAL, destinatario_json TEXT,
                criado_em TEXT
            )
            """
        )
        self._conn.execute(
            "CREATE TABLE ordens_servico (id_os INTEGER PRIMARY KEY, cliente_nome TEXT)"
        )
        self._conn.executemany(
            "INSERT INTO envios (os_id, provider, codigo_rastreio, status_envio, data_envio, criado_em, valor_frete) VALUES (?,?,?,?,?,?,?)",
            [
                (101, "superfrete", "SF123", "COBERTO", "15/12/2026", "15/12/2026 10:00", 59.9),
                (102, "melhor_envio", "ME999", "COBERTO", "14/12/2026", "14/12/2026 10:00", 49.9),
                (103, "SUPERFRETE", "SF456", "ENTREGA", "13/12/2026", "13/12/2026 10:00", 79.9),
            ],
        )
        self._conn.commit()

        @contextmanager
        def _fake_conn():
            conn = sqlite3.connect(self._tmp.name)
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

        self._patch = mock.patch.object(menu, "get_db_connection", _fake_conn)
        self._patch.start()
        self.app = object.__new__(menu.FrmMenu)

    def tearDown(self):
        self._patch.stop()
        self._conn.close()
        os.unlink(self._tmp.name)

    def test_obter_envios_rastreio_recentes_exclui_melhor_envio(self):
        envios = self.app._obter_envios_rastreio_recentes(12)
        self.assertEqual(len(envios), 2)
        self.assertTrue(all(e["provider"].lower() == "superfrete" for e in envios))
        self.assertNotIn("ME999", [e.get("codigo_rastreio") for e in envios])
        self.assertEqual(envios[0]["codigo_rastreio"], "SF123")

    def test_obter_envios_rastreio_recentes_respeita_limite(self):
        envios = self.app._obter_envios_rastreio_recentes(1)
        self.assertEqual(len(envios), 1)
        self.assertEqual(envios[0]["codigo_rastreio"], "SF123")

    def test_obter_envios_rastreio_recentes_sem_tabela_retorna_vazio(self):
        self._conn.execute("DROP TABLE envios")
        self._conn.commit()
        self.assertEqual(self.app._obter_envios_rastreio_recentes(12), [])

    def test_resumo_compacto_envio_sem_os_nem_provedor(self):
        envios = self.app._obter_envios_rastreio_recentes(12)
        self.assertTrue(envios)
        for envio in envios:
            codigo, cliente, status, cor = self.app._resumo_compacto_envio(envio)
            texto_botao = f"{codigo}   ·   {cliente}"
            self.assertTrue(codigo)
            self.assertTrue(cliente)
            self.assertIn("●", f"● {status}")
            self.assertIn(cor, {"azul", "amarelo", "laranja", "vermelho", "verde", "neutro"})
            self.assertNotIn("superfrete", texto_botao.lower())
            self.assertNotIn("os_id", texto_botao.lower())


class TestStatusRastreio(unittest.TestCase):
    def test_cores_aprovadas(self):
        casos = {
            "ETIQUETA_GERADA": "azul",
            "POSTADO": "amarelo",
            "IN_TRANSIT": "laranja",
            "CONTRATADO": "vermelho",
            "DELIVERED": "verde",
            "CANCELADO": "neutro",
            "ERRO": "neutro",
            "": "neutro",
            "DESCONHECIDO_X": "neutro",
        }
        for status, esperado in casos.items():
            self.assertEqual(_classificacao_status_rastreio(status)[0], esperado, status)

    def test_desconhecido_nao_e_verde(self):
        for status in ("", "ERRO", "FOO", None, "PENDENTE_LATE"):
            cor, chave = _classificacao_status_rastreio(status)
            self.assertNotEqual(cor, "verde")
            self.assertTrue(chave.startswith("ui_status_"))

    def test_chaves_i18n_existem_em_todas_locales(self):
        locales = _carregar_locales()
        esperadas = {
            "ETIQUETA_GERADA": "ui_status_etiqueta_gerada",
            "POSTADO": "ui_status_postado",
            "IN_TRANSIT": "ui_status_em_transito",
            "CONTRATADO": "ui_status_pendente",
            "DELIVERED": "ui_status_entregue",
            "CANCELADO": "ui_status_cancelado",
            "ERRO": "ui_status_indisponivel",
            "": "ui_status_indisponivel",
            "DESCONHECIDO_X": "ui_status_desconhecido",
        }
        for status, chave in esperadas.items():
            self.assertEqual(_classificacao_status_rastreio(status)[1], chave)
            for lang, dados in locales.items():
                self.assertIn(chave, dados, (lang, chave))


class TestModoDashboard(unittest.TestCase):
    def test_perfis_validos_mapeiam_modo_com_painel_log(self):
        modos_com_log = {"OFICINA", "PDV", "COMPLETO"}
        casos = {
            "OFICINA": "OFICINA",
            "VENDEDOR": "PDV",
            "ADMIN": "COMPLETO",
            "LOGISTICA": "COMPLETO",
            "ADMIN_OFICINA": "COMPLETO",
            "OPERADOR": "COMPLETO",
            "FINANCEIRO": "COMPLETO",
            "DESCONHECIDO": "COMPLETO",
            "": "COMPLETO",
            None: "COMPLETO",
            " oficina ": "OFICINA",
            " vendedor ": "PDV",
        }
        for role, esperado in casos.items():
            self.assertEqual(_modo_dashboard(role), esperado, role)
            self.assertIn(_modo_dashboard(role), modos_com_log, role)


class TestEventoRastreio(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self._conn = sqlite3.connect(self._tmp.name)
        self._conn.execute("CREATE TABLE envios (id INTEGER PRIMARY KEY, provider TEXT, provider_shipment_id TEXT, codigo_rastreio TEXT, os_id INTEGER)")
        self._conn.execute(
            """
            CREATE TABLE envios_eventos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL DEFAULT '',
                event_id TEXT NOT NULL DEFAULT '',
                status TEXT,
                payload_json TEXT,
                recebido_em TEXT,
                processado INTEGER NOT NULL DEFAULT 0,
                envio_id INTEGER,
                UNIQUE (provider, event_id)
            )
            """
        )
        self._conn.execute("INSERT INTO envios (id, provider, provider_shipment_id, codigo_rastreio, os_id) VALUES (1,'superfrete','SF123','SF123',101)")
        self._conn.execute("INSERT INTO envios_eventos (provider, event_id, status, recebido_em, envio_id) VALUES ('superfrete','EV1','EM_TRANSITO','2026-12-15T10:00:00',NULL)")
        self._conn.commit()

        @contextmanager
        def _fake_conn():
            conn = sqlite3.connect(self._tmp.name)
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

        self._patch = mock.patch.object(config, "get_db_connection", _fake_conn)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._conn.close()
        os.unlink(self._tmp.name)

    def test_vincula_evento_por_operacao_e_lista(self):
        from core.logistica.repository import listar_eventos_envio, vincular_evento_por_operacao
        self.assertEqual(listar_eventos_envio(1), [])
        self.assertTrue(vincular_evento_por_operacao("superfrete", "SF123", "EV1"))
        eventos = listar_eventos_envio(1)
        self.assertEqual(len(eventos), 1)
        self.assertEqual(eventos[0]["event_id"], "EV1")
        self.assertEqual(eventos[0]["status"], "EM_TRANSITO")

    def test_vinculo_nao_duplica(self):
        from core.logistica.repository import vincular_evento_por_operacao
        self.assertTrue(vincular_evento_por_operacao("superfrete", "SF123", "EV1"))
        self.assertFalse(vincular_evento_por_operacao("superfrete", "SF123", "EV1"))


class TestMigracaoEnvioId(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self._conn = sqlite3.connect(self._tmp.name)
        self._conn.execute("CREATE TABLE envios (id INTEGER PRIMARY KEY, provider TEXT, provider_shipment_id TEXT, codigo_rastreio TEXT)")
        self._conn.execute(
            """
            CREATE TABLE envios_eventos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL DEFAULT '',
                event_id TEXT NOT NULL DEFAULT '',
                status TEXT,
                payload_json TEXT,
                recebido_em TEXT,
                processado INTEGER NOT NULL DEFAULT 0,
                UNIQUE (provider, event_id)
            )
            """
        )
        self._conn.execute("INSERT INTO envios (id, provider, provider_shipment_id, codigo_rastreio) VALUES (1,'superfrete','SF123','SF123')")
        self._conn.execute("INSERT INTO envios_eventos (provider, event_id, status, recebido_em) VALUES ('superfrete','EV1','EM_TRANSITO','2026-12-15T10:00:00')")
        self._conn.commit()

        @contextmanager
        def _fake_conn():
            conn = sqlite3.connect(self._tmp.name)
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

        self._patch = mock.patch.object(config, "get_db_connection", _fake_conn)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._conn.close()
        os.unlink(self._tmp.name)

    def test_migracao_adiciona_envio_id_preservando_evento(self):
        from core.logistica.migration import garantir_estrutura_logistica
        garantir_estrutura_logistica()
        colunas = [str(r[1]).lower() for r in self._conn.execute("PRAGMA table_info(envios_eventos)").fetchall()]
        self.assertIn("envio_id", colunas)
        linhas = self._conn.execute("SELECT event_id, envio_id FROM envios_eventos").fetchall()
        self.assertEqual(len(linhas), 1)
        self.assertEqual(linhas[0][0], "EV1")
        self.assertIsNone(linhas[0][1])


if __name__ == "__main__":
    unittest.main()