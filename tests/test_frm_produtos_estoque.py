import sqlite3
import tempfile
import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

import config

_teste_dir = tempfile.mkdtemp(prefix="estoque_ui_")
config.CAMINHO_BANCO = _teste_dir + "/teste.db"
config.CAMINHO_LOG = _teste_dir + "/teste.log"

import menu


class Campo:
    def __init__(self, valor=""):
        self.valor = str(valor)

    def get(self):
        return self.valor

    def delete(self, *_args):
        self.valor = ""

    def insert(self, _indice, valor):
        self.valor = str(valor)


class Tabela:
    def __init__(self):
        self.itens = []

    def get_children(self):
        return tuple(range(len(self.itens)))

    def delete(self, item):
        self.itens.pop(item)

    def insert(self, _pai, _onde, values):
        self.itens.append(values)

    def selection(self):
        return ("item",)

    def item(self, _item, opcao):
        return (1,) if opcao == "values" else {"values": (1,)}

    def selection_remove(self, *_items):
        return None


class TestEdicaoProdutoEstoque(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            """CREATE TABLE produtos (
                id INTEGER PRIMARY KEY, nome TEXT, preco_custo REAL,
                preco_venda REAL, estoque INTEGER, ncm TEXT,
                compatibilidade TEXT, quantidade_minima INTEGER,
                aliquota_ibs REAL, aliquota_cbs REAL, valor_ibs REAL,
                valor_cbs REAL, reforma_tributaria_json TEXT
            )"""
        )
        self.conn.execute(
            """INSERT INTO produtos VALUES
               (1, 'CARRETILHA MARLIN', 100, 150, 4, '12345678', 'PESCA', 3,
                0.1, 0.2, 1.5, 3, '{"origem":"teste"}')"""
        )
        self.conn.commit()
        self.ui = SimpleNamespace(
            tabela=Tabela(),
            _produto_em_edicao=None,
            _reforma_visivel=False,
            _colunas_produtos=MethodType(menu.FrmProdutos._colunas_produtos, SimpleNamespace()),
            carregar_dados=Mock(),
            _alternar_painel_reforma_tributaria=Mock(),
        )
        for campo in (
            "ent_nome", "ent_compat", "ent_ncm", "ent_custo", "ent_margem",
            "ent_venda", "ent_qtd", "ent_qtd_min", "ent_aliquota_ibs",
            "ent_aliquota_cbs", "ent_valor_ibs", "ent_valor_cbs", "ent_reforma_json",
        ):
            setattr(self.ui, campo, Campo())

    def tearDown(self):
        self.conn.close()

    def test_editar_atualiza_produto_selecionado_sem_duplicar_e_preserva_fiscal(self):
        with patch.object(menu, "get_db_connection", return_value=self.conn), patch.object(
            menu.messagebox, "showwarning"
        ):
            menu.FrmProdutos.editar_produto(self.ui)

        self.assertEqual(self.ui.ent_nome.get(), "CARRETILHA MARLIN")
        self.assertEqual(self.ui._produto_em_edicao, 1)
        self.ui.ent_nome.valor = "CARRETILHA MARLIN PRO"

        with patch.object(menu, "get_db_connection", return_value=self.conn), patch.object(
            menu, "garantir_estrutura_reforma_tributaria"
        ), patch.object(menu.messagebox, "showinfo"), patch.object(menu.messagebox, "showerror"):
            menu.FrmProdutos.salvar_produto(self.ui)

        produto = self.conn.execute(
            "SELECT nome, aliquota_ibs, aliquota_cbs, valor_ibs, valor_cbs, reforma_tributaria_json FROM produtos"
        ).fetchone()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM produtos").fetchone()[0], 1)
        self.assertEqual(produto, ("CARRETILHA MARLIN PRO", 0.1, 0.2, 1.5, 3.0, '{"origem":"teste"}'))

    def test_salvar_produto_novo_continua_inserindo_registro(self):
        self.ui.ent_nome.valor = "NOVO PRODUTO"
        self.ui.ent_custo.valor = "10"
        self.ui.ent_venda.valor = "15"
        self.ui.ent_qtd.valor = "2"

        with patch.object(menu, "get_db_connection", return_value=self.conn), patch.object(
            menu, "garantir_estrutura_reforma_tributaria"
        ), patch.object(menu.messagebox, "showinfo"), patch.object(menu.messagebox, "showerror"):
            menu.FrmProdutos.salvar_produto(self.ui)

        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM produtos").fetchone()[0], 2)

    def test_pesquisa_existente_filtra_produtos_pelo_termo_digitado(self):
        self.conn.execute(
            "INSERT INTO produtos (nome, preco_custo, preco_venda, estoque, ncm, compatibilidade) "
            "VALUES ('MOTOR ELETRICO', 20, 30, 2, '87654321', 'BARCO')"
        )
        self.conn.commit()
        self.ui.ent_busca_estoque = Campo("87654321")

        with patch.object(menu, "get_db_connection", return_value=self.conn):
            menu.FrmProdutos.carregar_dados(self.ui)

        self.assertEqual(len(self.ui.tabela.itens), 1)
        self.assertEqual(self.ui.tabela.itens[0][1], "MOTOR ELETRICO")


if __name__ == "__main__":
    unittest.main()
