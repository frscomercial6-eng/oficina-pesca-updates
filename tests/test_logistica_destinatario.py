# -*- coding: utf-8 -*-
"""Testes da leitura/preparação dos dados do DESTINATÁRIO (Etapa 5D.2).

Utiliza banco SQLite temporário isolado; não executa migrations no banco real
e verifica explicitamente que a leitura não grava dados.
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

config.CAMINHO_LOG = os.path.join(tempfile.mkdtemp(prefix="log_dest_test_"), "teste.log")

from core.logistica.destinatario import (
    combinar_enderecos,
    obter_dados_destinatario,
    preparar_destinatario,
)

_DDL = """
CREATE TABLE IF NOT EXISTS clientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT,
    telefone TEXT,
    email TEXT,
    cpf_cnpj TEXT,
    cep TEXT,
    rua TEXT,
    numero TEXT,
    bairro TEXT,
    cidade TEXT,
    estado TEXT,
    data_cadastro TEXT
)
"""


class _BaseDest(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self._conns = []

        self.patcher = patch("core.logistica.destinatario.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            self._conns.append(conn)
            return conn

        self._get_conn = _get_conn
        self.mock_get_db.side_effect = _get_conn

        with _get_conn() as conn:
            conn.execute(_DDL)
            conn.commit()

    def tearDown(self):
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        self.patcher.stop()
        try:
            os.remove(self.temp_db_path)
        except OSError:
            pass

    def _inserir(self, **campos):
        base = {
            "nome": "", "telefone": "", "email": "", "cpf_cnpj": "",
            "cep": "", "rua": "", "numero": "", "bairro": "",
            "cidade": "", "estado": "",
        }
        base.update(campos)
        with self._get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO clientes "
                "(nome, telefone, email, cpf_cnpj, cep, rua, numero, bairro, cidade, estado) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    base["nome"], base["telefone"], base["email"], base["cpf_cnpj"],
                    base["cep"], base["rua"], base["numero"], base["bairro"],
                    base["cidade"], base["estado"],
                ),
            )
            conn.commit()
            return cur.lastrowid

    def _snapshot(self):
        with self._get_conn() as conn:
            return conn.execute(
                "SELECT nome, telefone, email, cpf_cnpj, cep, rua, numero, "
                "bairro, cidade, estado FROM clientes"
            ).fetchall()


class TestDestinatario(_BaseDest):
    def test_cadastro_completo(self):
        cid = self._inserir(
            nome="Ana", telefone="1199", email="a@x.com",
            cpf_cnpj="12345678900", cep="01000-000", rua="Rua A",
            numero="10", bairro="Centro", cidade="SP", estado="SP",
        )
        dados = obter_dados_destinatario(cid)
        self.assertIsNotNone(dados)
        self.assertEqual(dados["cliente_id"], cid)
        self.assertEqual(dados["nome"], "Ana")
        self.assertEqual(dados["telefone"], "1199")
        self.assertEqual(dados["cep"], "01000-000")
        self.assertEqual(dados["rua"], "Rua A")
        self.assertEqual(dados["numero"], "10")
        self.assertEqual(dados["bairro"], "Centro")
        self.assertEqual(dados["cidade"], "SP")
        self.assertEqual(dados["estado"], "SP")
        self.assertEqual(dados["complemento"], "")
        self.assertTrue(dados["pronto_para_cotacao"])
        self.assertEqual(dados["campos_pendentes"], [])

    def test_cadastro_incompleto(self):
        cid = self._inserir(nome="Beto", telefone="1188")
        dados = obter_dados_destinatario(cid)
        self.assertFalse(dados["pronto_para_cotacao"])
        for rotulo in ("CEP", "Rua", "Número", "Bairro", "Cidade", "Estado", "E-mail"):
            self.assertIn(rotulo, dados["campos_pendentes"])

    def test_cliente_inexistente(self):
        self.assertIsNone(obter_dados_destinatario(9999))

    def test_id_invalido(self):
        for invalido in (0, -1, True, 10.0, "", "abc", None):
            self.assertIsNone(obter_dados_destinatario(invalido))
        # String numérica válida é aceita.
        cid = self._inserir(nome="C")
        self.assertIsNotNone(obter_dados_destinatario(str(cid)))

    def test_endereco_historico_presente(self):
        cid = self._inserir(nome="D", cep="01000-000", rua="Rua Cad", numero="1",
                            bairro="B", cidade="C", estado="E", telefone="9")
        os_resultado = {"cliente_endereco": "Rua Antiga, 99 - Local X"}
        preparado = preparar_destinatario(cid, os_resultado)
        self.assertEqual(preparado["endereco_os_original"], "Rua Antiga, 99 - Local X")
        # Cadastral permanece o oficial.
        self.assertEqual(preparado["endereco_cadastral"]["rua"], "Rua Cad")

    def test_endereco_historico_ausente(self):
        cid = self._inserir(nome="E", cep="01000-000", rua="Rua Cad", numero="1",
                            bairro="B", cidade="C", estado="E", telefone="9")
        preparado = preparar_destinatario(cid, {"cliente_endereco": ""})
        self.assertEqual(preparado["endereco_os_original"], "")

    def test_cadastral_e_historico_diferentes_separados(self):
        cid = self._inserir(nome="F", cep="11111-111", rua="Rua Nova", numero="2",
                            bairro="BN", cidade="CN", estado="EN", telefone="8")
        preparado = preparar_destinatario(
            cid, {"cliente_endereco": "Rua Velha, 1 - Centro"}
        )
        self.assertEqual(preparado["endereco_cadastral"]["rua"], "Rua Nova")
        self.assertEqual(preparado["endereco_cadastral"]["cep"], "11111-111")
        self.assertEqual(preparado["endereco_os_original"], "Rua Velha, 1 - Centro")
        # Histórico não vira estruturado.
        self.assertEqual(preparado["endereco_cadastral"]["numero"], "2")

    def test_complemento_ausente(self):
        cid = self._inserir(nome="G", telefone="7", cep="1", rua="r", numero="1",
                            bairro="b", cidade="c", estado="e")
        dados = obter_dados_destinatario(cid)
        self.assertEqual(dados["complemento"], "")

    def test_nenhuma_escrita_no_banco(self):
        cid = self._inserir(nome="H", telefone="6")
        antes = self._snapshot()
        obter_dados_destinatario(cid)
        preparar_destinatario(cid, {"cliente_endereco": "x"})
        depois = self._snapshot()
        self.assertEqual(antes, depois)

    def test_erro_de_leitura_sem_dados_ficticios(self):
        self.mock_get_db.side_effect = sqlite3.OperationalError("falha")
        self.assertIsNone(obter_dados_destinatario(1))

    def test_cpf_cnpj_nao_exposto_integral(self):
        cid = self._inserir(nome="I", telefone="5", cpf_cnpj="12345678901234")
        dados = obter_dados_destinatario(cid)
        # Apenas os 2 últimos dígitos permanecem; o valor integral não aparece.
        self.assertNotIn("12345678901234", dados["cpf_cnpj"])
        self.assertTrue(dados["cpf_cnpj"].endswith("34"))
        self.assertTrue(dados["cpf_cnpj"].startswith("*"))

    def test_combinar_sem_destinatario(self):
        combinado = combinar_enderecos(None, "Rua Livre")
        self.assertIsNone(combinado["endereco_cadastral"])
        self.assertEqual(combinado["endereco_os_original"], "Rua Livre")
        self.assertFalse(combinado["pronto_para_cotacao"])


if __name__ == "__main__":
    unittest.main()