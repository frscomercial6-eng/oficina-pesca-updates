# -*- coding: utf-8 -*-
"""Testes da consulta somente leitura de O.S. para a Logística (Etapa 4B).

Utiliza banco SQLite temporário isolado; não executa migrations no banco real.
"""

import json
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

config.CAMINHO_LOG = os.path.join(tempfile.mkdtemp(prefix="log_os_test_"), "teste.log")

from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.os_read import obter_os_para_logistica

_CAMPOS_OS = (
    "id", "cliente", "telefone_cliente_whatsapp", "equipamento", "defeito",
    "resumo_equipamento_defeito", "status", "status_entrega", "valor_total",
    "data", "data_finalizacao", "data_entrega", "itens_detalhes",
    "dados_adicionais",
)


class TestLogisticaOsRead(unittest.TestCase):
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

        with _get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS orcamentos_aguardo (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cliente TEXT,
                    telefone_cliente_whatsapp TEXT,
                    equipamento TEXT,
                    defeito TEXT,
                    resumo_equipamento_defeito TEXT,
                    status TEXT,
                    status_entrega TEXT,
                    valor_total REAL,
                    data TEXT,
                    data_finalizacao TEXT,
                    data_entrega TEXT,
                    itens_detalhes TEXT,
                    dados_adicionais TEXT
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

    def _inserir_os(self, os_id=None, **campos):
        base = {campo: None for campo in _CAMPOS_OS}
        base.update(campos)
        if os_id is not None:
            base["id"] = os_id
        colunas = list(base.keys())
        placeholders = ", ".join(["?"] * len(colunas))
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                f"INSERT INTO orcamentos_aguardo ({', '.join(colunas)}) VALUES ({placeholders})",
                tuple(base[c] for c in colunas),
            )
            conn.commit()
            return cur.lastrowid

    def _inserir_envio(self, os_id, provider="superfrete", status="POSTADO"):
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO envios (os_id, provider, status_envio, criado_em, atualizado_em)
                VALUES (?, ?, ?, 'agora', 'agora')
                """,
                (os_id, provider, status),
            )
            conn.commit()
            return cur.lastrowid

    def _snapshot(self):
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT {', '.join(_CAMPOS_OS)} FROM orcamentos_aguardo ORDER BY id")
            return cur.fetchall()

    # -- Testes ------------------------------------------------------------

    def test_os_existente_dados_completos(self):
        self._inserir_os(
            os_id=10,
            cliente="Cliente A",
            telefone_cliente_whatsapp="1199999",
            equipamento="Motor",
            defeito="Falha",
            resumo_equipamento_defeito="Motor - Falha",
            status="APROVADO",
            status_entrega="PENDENTE",
            valor_total=100.0,
            data="01/01/2026",
            data_finalizacao="Vazio",
            data_entrega="Vazio",
        )
        resultado = obter_os_para_logistica(10)
        self.assertIsNotNone(resultado)
        self.assertEqual(resultado["os"]["id"], 10)
        self.assertEqual(resultado["os"]["cliente"], "Cliente A")
        self.assertEqual(resultado["os"]["status"], "APROVADO")
        self.assertEqual(resultado["envios"], [])

    def test_os_inexistente_retorna_none(self):
        self.assertIsNone(obter_os_para_logistica(999))

    def test_endereco_presente(self):
        adicionais = json.dumps({"cliente_endereco": "Rua X, 1"})
        self._inserir_os(os_id=11, dados_adicionais=adicionais)
        resultado = obter_os_para_logistica(11)
        self.assertEqual(resultado["cliente_endereco"], "Rua X, 1")

    def test_endereco_ausente(self):
        self._inserir_os(os_id=12, dados_adicionais=json.dumps({}))
        resultado = obter_os_para_logistica(12)
        self.assertEqual(resultado["cliente_endereco"], "")

    def test_dados_adicionais_invalidos(self):
        self._inserir_os(os_id=13, dados_adicionais="{nao json")
        resultado = obter_os_para_logistica(13)
        self.assertEqual(resultado["cliente_endereco"], "")
        # Original preservado.
        self.assertEqual(resultado["os"]["dados_adicionais"], "{nao json")

    def test_itens_validos(self):
        itens = [["Produto", "1", "10.0", "ATIVO"]]
        self._inserir_os(os_id=14, itens_detalhes=json.dumps(itens))
        resultado = obter_os_para_logistica(14)
        self.assertEqual(resultado["itens"], itens)

    def test_itens_null(self):
        self._inserir_os(os_id=15, itens_detalhes=None)
        resultado = obter_os_para_logistica(15)
        self.assertEqual(resultado["itens"], [])

    def test_itens_invalidos(self):
        self._inserir_os(os_id=16, itens_detalhes="nao json")
        resultado = obter_os_para_logistica(16)
        self.assertEqual(resultado["itens"], [])
        self.assertEqual(resultado["os"]["itens_detalhes"], "nao json")

    def test_os_sem_envios(self):
        self._inserir_os(os_id=20)
        resultado = obter_os_para_logistica(20)
        self.assertEqual(resultado["envios"], [])

    def test_os_com_um_envio(self):
        self._inserir_os(os_id=21)
        self._inserir_envio(21)
        resultado = obter_os_para_logistica(21)
        self.assertEqual(len(resultado["envios"]), 1)
        self.assertEqual(resultado["envios"][0]["os_id"], 21)

    def test_os_com_varios_envios(self):
        self._inserir_os(os_id=22)
        self._inserir_envio(22, provider="superfrete")
        self._inserir_envio(22, provider="melhor_envio")
        resultado = obter_os_para_logistica(22)
        self.assertEqual(len(resultado["envios"]), 2)

    def test_envios_de_outra_os_nao_aparecem(self):
        self._inserir_os(os_id=30)
        self._inserir_os(os_id=31)
        self._inserir_envio(30)
        self._inserir_envio(31)
        self._inserir_envio(31)
        resultado = obter_os_para_logistica(30)
        self.assertEqual(len(resultado["envios"]), 1)
        self.assertEqual(resultado["envios"][0]["os_id"], 30)

    def test_identificador_invalido(self):
        self.assertIsNone(obter_os_para_logistica("abc"))
        self.assertIsNone(obter_os_para_logistica(None))
        self.assertIsNone(obter_os_para_logistica(""))

    def test_identificador_booleano_rejeitado(self):
        self.assertIsNone(obter_os_para_logistica(True))
        self.assertIsNone(obter_os_para_logistica(False))

    def test_identificador_float_rejeitado(self):
        self.assertIsNone(obter_os_para_logistica(10.8))
        self.assertIsNone(obter_os_para_logistica(10.0))

    def test_identificador_zero_e_negativo_rejeitados(self):
        self.assertIsNone(obter_os_para_logistica(0))
        self.assertIsNone(obter_os_para_logistica(-1))
        self.assertIsNone(obter_os_para_logistica("-1"))

    def test_identificador_string_com_espacos_valido(self):
        self._inserir_os(os_id=10)
        resultado = obter_os_para_logistica(" 10 ")
        self.assertIsNotNone(resultado)
        self.assertEqual(resultado["os"]["id"], 10)

    def test_identificador_string_decimal_rejeitado(self):
        self.assertIsNone(obter_os_para_logistica("10.8"))

    def test_consulta_nao_altera_registros(self):
        self._inserir_os(os_id=40, cliente="Original", itens_detalhes="[]", dados_adicionais="{}")
        antes = self._snapshot()
        obter_os_para_logistica(40)
        depois = self._snapshot()
        self.assertEqual(antes, depois)

    # -- Equipamentos (Etapa 5D.7A) ---------------------------------------

    def _inserir_com_equipamentos(self, os_id, equipamentos, **campos):
        adicionais = json.dumps({"equipamentos": equipamentos})
        return self._inserir_os(os_id=os_id, dados_adicionais=adicionais, **campos)

    def test_um_equipamento(self):
        self._inserir_com_equipamentos(
            50, [{"equipamento": "Motor", "defeito": "Falha", "itens": []}]
        )
        resultado = obter_os_para_logistica(50)
        self.assertEqual(len(resultado["equipamentos"]), 1)
        eq = resultado["equipamentos"][0]
        self.assertEqual(eq["ref"], "equip-0")
        self.assertEqual(eq["descricao"], "Motor")
        self.assertEqual(eq["defeito"], "Falha")
        self.assertEqual(eq["itens"], [])
        self.assertTrue(eq["assinatura"])

    def test_multiplos_equipamentos(self):
        self._inserir_com_equipamentos(
            51,
            [
                {"equipamento": "A", "defeito": "D1", "itens": [["x", "1", "1", "1", "ATIVO"]]},
                {"equipamento": "B", "defeito": "D2", "itens": []},
            ],
        )
        resultado = obter_os_para_logistica(51)
        self.assertEqual([e["ref"] for e in resultado["equipamentos"]], ["equip-0", "equip-1"])
        self.assertEqual([e["descricao"] for e in resultado["equipamentos"]], ["A", "B"])

    def test_legada_sem_equipamentos(self):
        self._inserir_os(
            os_id=52, equipamento="Antigo", defeito="Defeito",
            itens_detalhes=json.dumps([["P", "1", "2", "2", "ATIVO"]]),
            dados_adicionais=json.dumps({}),
        )
        resultado = obter_os_para_logistica(52)
        self.assertEqual(len(resultado["equipamentos"]), 1)
        eq = resultado["equipamentos"][0]
        self.assertEqual(eq["ref"], "equip-0")
        self.assertEqual(eq["descricao"], "Antigo")
        self.assertEqual(eq["defeito"], "Defeito")
        self.assertEqual(eq["itens"], [["P", "1", "2", "2", "ATIVO"]])

    def test_dados_adicionais_invalidos(self):
        self._inserir_os(os_id=53, equipamento="X", defeito="Y", dados_adicionais="{nao json")
        resultado = obter_os_para_logistica(53)
        self.assertEqual(len(resultado["equipamentos"]), 1)
        self.assertEqual(resultado["equipamentos"][0]["descricao"], "X")
        self.assertEqual(resultado["os"]["dados_adicionais"], "{nao json")

    def test_equipamento_sem_descricao(self):
        self._inserir_com_equipamentos(54, [{"defeito": "Somente defeito", "itens": []}])
        resultado = obter_os_para_logistica(54)
        eq = resultado["equipamentos"][0]
        self.assertEqual(eq["descricao"], "")
        self.assertEqual(eq["defeito"], "Somente defeito")

    def test_itens_por_equipamento(self):
        itens_a = [["A1", "1", "10", "10", "ATIVO"]]
        itens_b = [["B1", "2", "5", "10", "AGUARDANDO"]]
        self._inserir_com_equipamentos(
            55,
            [
                {"equipamento": "A", "defeito": "", "itens": itens_a},
                {"equipamento": "B", "defeito": "", "itens": itens_b},
            ],
        )
        resultado = obter_os_para_logistica(55)
        self.assertEqual(resultado["equipamentos"][0]["itens"], itens_a)
        self.assertEqual(resultado["equipamentos"][1]["itens"], itens_b)
        # Não duplica os itens no nível da O.S.
        self.assertEqual(resultado["itens"], [])

    def test_ordem_preservada(self):
        self._inserir_com_equipamentos(
            56,
            [
                {"equipamento": "Primeiro", "defeito": "", "itens": []},
                {"equipamento": "Segundo", "defeito": "", "itens": []},
                {"equipamento": "Terceiro", "defeito": "", "itens": []},
            ],
        )
        resultado = obter_os_para_logistica(56)
        self.assertEqual(
            [e["descricao"] for e in resultado["equipamentos"]],
            ["Primeiro", "Segundo", "Terceiro"],
        )

    def test_assinatura_deterministica(self):
        self._inserir_com_equipamentos(
            57, [{"equipamento": "A", "defeito": "D", "itens": [["i", "1", "1", "1", "ATIVO"]]}]
        )
        a = obter_os_para_logistica(57)["equipamentos"][0]["assinatura"]
        b = obter_os_para_logistica(57)["equipamentos"][0]["assinatura"]
        self.assertEqual(a, b)
        self.assertEqual(len(a), 64)

    def test_assinatura_muda_com_dados(self):
        self._inserir_com_equipamentos(58, [{"equipamento": "A", "defeito": "D", "itens": []}])
        self._inserir_com_equipamentos(59, [{"equipamento": "A", "defeito": "D2", "itens": []}])
        a = obter_os_para_logistica(58)["equipamentos"][0]["assinatura"]
        b = obter_os_para_logistica(59)["equipamentos"][0]["assinatura"]
        self.assertNotEqual(a, b)

    def test_preserva_itens_e_demais_campos(self):
        itens = [["Produto", "1", "10.0", "ATIVO"]]
        self._inserir_os(
            os_id=60, cliente="C", equipamento="E", defeito="F",
            itens_detalhes=json.dumps(itens), dados_adicionais=json.dumps({}),
        )
        resultado = obter_os_para_logistica(60)
        self.assertEqual(resultado["itens"], itens)
        self.assertEqual(resultado["os"]["equipamento"], "E")
        self.assertEqual(resultado["os"]["defeito"], "F")
        self.assertEqual(resultado["cliente_endereco"], "")
        self.assertEqual(resultado["envios"], [])

    def test_equipamentos_nao_alteram_registros(self):
        self._inserir_com_equipamentos(
            61, [{"equipamento": "A", "defeito": "D", "itens": [["i", "1", "1", "1", "ATIVO"]]}]
        )
        antes = self._snapshot()
        obter_os_para_logistica(61)
        depois = self._snapshot()
        self.assertEqual(antes, depois)


if __name__ == "__main__":
    unittest.main()