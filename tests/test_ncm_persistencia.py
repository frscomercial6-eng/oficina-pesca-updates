# -*- coding: utf-8 -*-
"""Fase NCM — persistência de produtos.ncm em bancos novos/antigos e automação.

Itens 1-12 da fase: schema novo com ncm, migração aditiva/idempotente em
banco antigo sem perder dados, preenchimento único >= 0,8, ambíguo/baixa
confiança apresenta sugestões sem preencher, nenhuma correspondência deixa
o campo livre, NCM manual nunca sobrescrito, salvar->reabrir->editar
preserva, compatibilidade com bancos antigos e pt_BR/en_US/es-419.
Usa exclusivamente bancos sintéticos temporários.
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_teste_dir = tempfile.mkdtemp(prefix="ncm_persistencia_")
import config  # noqa: E402

config.CAMINHO_BANCO = os.path.join(_teste_dir, "teste.db")
config.CAMINHO_LOG = os.path.join(_teste_dir, "teste.log")

import menu  # noqa: E402,F401
from core.i18n import set_locale, t  # noqa: E402


class Campo:
    def __init__(self, valor=""):
        self.valor = str(valor)

    def get(self):
        return self.valor

    def delete(self, *_args):
        self.valor = ""

    def insert(self, _indice, valor):
        self.valor = str(valor)


class TabelaFake:
    def __init__(self, valores):
        self._valores = valores

    def selection(self):
        return ("item",)

    def item(self, _item, opcao):
        return self._valores if opcao == "values" else {"values": self._valores}


class BancoSinteticoCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ncm_db_")
        self.db_path = os.path.join(self.temp_dir, "sintetico.db")
        self._patchers = []
        self._patchers.append(patch.object(config, "CAMINHO_BANCO", self.db_path))
        if hasattr(config, "_restaurar_banco_por_backup_se_necessario"):
            self._patchers.append(patch.object(
                config, "_restaurar_banco_por_backup_se_necessario", return_value=(False, "")
            ))

        def _factory():
            return sqlite3.connect(self.db_path)

        self._factory = _factory
        self._patchers.append(patch.object(config, "get_db_connection", side_effect=_factory))
        self._patchers.append(patch.object(menu, "get_db_connection", side_effect=_factory))
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in reversed(self._patchers):
            p.stop()
        try:
            os.remove(self.db_path)
        except OSError:
            pass
        try:
            os.rmdir(self.temp_dir)
        except OSError:
            pass

    def _colunas_produtos(self):
        conn = sqlite3.connect(self.db_path)
        try:
            return [str(r[1]).lower() for r in conn.execute("PRAGMA table_info(produtos)").fetchall()]
        finally:
            conn.close()

    def _criar_produtos_antigo(self, com_ncm=False, valor_ncm=None):
        conn = sqlite3.connect(self.db_path)
        try:
            col_ncm = ", ncm VARCHAR(8)" if com_ncm else ""
            conn.execute(f"""
                CREATE TABLE produtos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL,
                    preco_custo REAL DEFAULT 0,
                    preco_venda REAL DEFAULT 0,
                    estoque INTEGER DEFAULT 0{col_ncm}
                )""")
            if com_ncm:
                conn.execute(
                    "INSERT INTO produtos (nome, preco_custo, preco_venda, estoque, ncm) "
                    "VALUES ('PRODUTO LEGADO', 10, 20, 5, ?)",
                    (valor_ncm,),
                )
            else:
                conn.execute(
                    "INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) "
                    "VALUES ('PRODUTO LEGADO', 10, 20, 5)"
                )
            conn.commit()
        finally:
            conn.close()


class TestSchemaNcm(BancoSinteticoCase):
    # 1. Banco totalmente novo contém ncm
    def test_01_banco_novo_contem_ncm(self):
        config.inicializar_banco()
        self.assertIn("ncm", self._colunas_produtos())

    # 2. Banco antigo sem ncm: adiciona sem perder dados
    def test_02_banco_antigo_sem_ncm_migra_preservando_dados(self):
        self._criar_produtos_antigo(com_ncm=False)
        config.inicializar_banco()
        self.assertIn("ncm", self._colunas_produtos())
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT nome, preco_custo, preco_venda, estoque, ncm FROM produtos"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[:4], ("PRODUTO LEGADO", 10.0, 20.0, 5))
        self.assertIsNone(row[4])

    # 3. Inicialização repetida: idempotente, sem duplicar coluna nem erro
    def test_03_inicializacao_repetida_idempotente(self):
        self._criar_produtos_antigo(com_ncm=False)
        config.inicializar_banco()
        config.inicializar_banco()
        menu.verificar_e_criar_tabelas()
        cols = self._colunas_produtos()
        self.assertEqual(cols.count("ncm"), 1)
        conn = sqlite3.connect(self.db_path)
        try:
            total = conn.execute("SELECT COUNT(*) FROM produtos").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(total, 1)

    # 3b. verificar_e_criar_tabelas (menu) também adiciona em banco antigo
    def test_03b_verificar_menu_adiciona_ncm(self):
        self._criar_produtos_antigo(com_ncm=False)
        menu.verificar_e_criar_tabelas()
        self.assertIn("ncm", self._colunas_produtos())

    # 11. Banco antigo já com ncm: valor existente preservado
    def test_11_banco_antigo_com_ncm_preserva_valor(self):
        self._criar_produtos_antigo(com_ncm=True, valor_ncm="12345678")
        config.inicializar_banco()
        conn = sqlite3.connect(self.db_path)
        try:
            valor = conn.execute("SELECT ncm FROM produtos WHERE nome = 'PRODUTO LEGADO'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(valor, "12345678")


class TestAutomacaoNcm(unittest.TestCase):
    def _ui(self, nome="", ncm=""):
        ui = SimpleNamespace(ent_nome=Campo(nome), ent_ncm=Campo(ncm))
        ui._buscar_ncm_em_segundo_produto = lambda n: menu.FrmProdutos._buscar_ncm_em_segundo_produto(ui, n)
        return ui

    def _resultado(self, codigo, confianca, descricao="Rolamento"):
        return {
            "codigo": codigo,
            "codigo_formatado": ".".join([codigo[i:i+2] for i in range(0, 8, 2)]),
            "descricao": descricao,
            "confianca": confianca,
        }

    # 4. Correspondência única com confiança >= 0,8 (inclusive no limiar)
    def test_04_unica_confiavel_preenche_automatico(self):
        ui = self._ui(nome="Rolamento SMR 95 ZZ")
        with patch("menu.buscar_ncm", return_value=[self._resultado("84821010", 0.8)]), \
                patch.object(menu.messagebox, "showinfo") as info:
            menu.FrmProdutos._on_nome_focus_out(ui, None)
            self.assertEqual(ui.ent_ncm.get(), "84821010")
            info.assert_not_called()

    # 5. Ambígua: sugestões, sem preencher
    def test_05_ambiguas_apresenta_sugestoes(self):
        ui = self._ui(nome="Rolamento")
        resultados = [self._resultado("84821010", 0.9, "A"), self._resultado("84822020", 0.85, "B")]
        with patch("menu.buscar_ncm", return_value=resultados), patch.object(menu.messagebox, "showinfo") as info:
            menu.FrmProdutos._on_nome_focus_out(ui, None)
            self.assertEqual(ui.ent_ncm.get(), "")
            info.assert_called_once()

    # 6. Confiança baixa: sugestões, sem preencher indevidamente
    def test_06_baixa_confianca_apresenta_sugestoes(self):
        ui = self._ui(nome="Item generico")
        resultados = [self._resultado("11111111", 0.5, "A"), self._resultado("22222222", 0.4, "B")]
        with patch("menu.buscar_ncm", return_value=resultados), patch.object(menu.messagebox, "showinfo") as info:
            menu.FrmProdutos._on_nome_focus_out(ui, None)
            self.assertEqual(ui.ent_ncm.get(), "")
            info.assert_called_once()

    # 7. Nenhuma correspondência: campo livre para digitação manual
    def test_07_nenhuma_correspondencia_campo_livre(self):
        ui = self._ui(nome="Produto inexistente XYZ")
        with patch("menu.buscar_ncm", return_value=[]), patch.object(menu.messagebox, "showinfo") as info:
            menu.FrmProdutos._on_nome_focus_out(ui, None)
            self.assertEqual(ui.ent_ncm.get(), "")
            info.assert_not_called()
        ui.ent_ncm.insert(0, "95030000")  # usuário digita manualmente
        self.assertEqual(ui.ent_ncm.get(), "95030000")

    # 8. NCM manual nunca sobrescrito por automação posterior
    def test_08_manual_nunca_sobrescrito(self):
        ui = self._ui(nome="Rolamento SMR 95 ZZ", ncm="11223344")
        with patch("menu.buscar_ncm", return_value=[self._resultado("84821010", 0.99)]), \
                patch.object(menu.messagebox, "showinfo") as info, \
                patch.object(menu.messagebox, "askyesno") as ask:
            menu.FrmProdutos._on_nome_focus_out(ui, None)
            self.assertEqual(ui.ent_ncm.get(), "11223344")
            info.assert_not_called()
            ask.assert_not_called()


class TestPersistenciaNcm(BancoSinteticoCase):
    def _ui_produto(self, pid=None):
        ui = SimpleNamespace(
            tabela=TabelaFake((pid or 0, "X")),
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
            setattr(ui, campo, Campo())
        ui.ent_qtd_min.valor = "3"
        return ui

    # 9+10. Salvar -> reabrir (editar) -> salvar: NCM manual permanece gravado;
    # edição posterior pelo usuário pode alterar manualmente para outro valor.
    def test_09_10_salvar_reabrir_editar_preserva_ncm_manual(self):
        config.inicializar_banco()
        self.assertIn("ncm", self._colunas_produtos())

        ui = self._ui_produto()
        ui.ent_nome.valor = "ROLAMENTO TESTE NCM"
        ui.ent_ncm.valor = "95030000"
        ui.ent_custo.valor = "10"
        ui.ent_venda.valor = "20"
        ui.ent_qtd.valor = "3"
        with patch.object(menu.messagebox, "showinfo"), patch.object(menu.messagebox, "showerror"):
            menu.FrmProdutos.salvar_produto(ui)

        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT id, ncm FROM produtos WHERE nome = 'ROLAMENTO TESTE NCM'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        pid, ncm_gravado = row
        self.assertEqual(ncm_gravado, "95030000")

        # Reabrir para edição: NCM carregado; automação não sobrescreve.
        ui2 = self._ui_produto(pid)
        with patch.object(menu.messagebox, "showwarning"):
            menu.FrmProdutos.editar_produto(ui2)
        self.assertEqual(ui2.ent_ncm.get(), "95030000")
        with patch("menu.buscar_ncm", return_value=[{
            "codigo": "84821010", "codigo_formatado": "8482.10.10",
            "descricao": "Rolamento", "confianca": 0.99,
        }]):
            menu.FrmProdutos._on_nome_focus_out(ui2, None)
        self.assertEqual(ui2.ent_ncm.get(), "95030000")

        # Editar só o nome: NCM manual preservado, sem duplicar.
        ui2.ent_nome.valor = "ROLAMENTO TESTE NCM EDITADO"
        with patch.object(menu.messagebox, "showinfo"), patch.object(menu.messagebox, "showerror"):
            menu.FrmProdutos.salvar_produto(ui2)
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute("SELECT id, nome, ncm FROM produtos").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [(pid, "ROLAMENTO TESTE NCM EDITADO", "95030000")])

        # Usuário altera manualmente: novo valor persiste.
        ui3 = self._ui_produto(pid)
        with patch.object(menu.messagebox, "showwarning"):
            menu.FrmProdutos.editar_produto(ui3)
        ui3.ent_ncm.valor = "84821010"
        with patch.object(menu.messagebox, "showinfo"), patch.object(menu.messagebox, "showerror"):
            menu.FrmProdutos.salvar_produto(ui3)
        conn = sqlite3.connect(self.db_path)
        try:
            valor = conn.execute("SELECT ncm FROM produtos WHERE id = ?", (pid,)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(valor, "84821010")


class TestIdiomasNcm(unittest.TestCase):
    # 12. Mensagens de sugestão de NCM em pt_BR / en_US / es-419
    def test_12_mensagens_sugestao_nos_tres_idiomas(self):
        ui = SimpleNamespace(ent_nome=Campo("Rolamento X"), ent_ncm=Campo(""))
        ui._buscar_ncm_em_segundo_produto = lambda n: menu.FrmProdutos._buscar_ncm_em_segundo_produto(ui, n)
        ambiguos = [
            {"codigo": "11111111", "codigo_formatado": "1111.11.11", "descricao": "Opção A", "confianca": 0.9},
            {"codigo": "22222222", "codigo_formatado": "2222.22.22", "descricao": "Opção B", "confianca": 0.85},
        ]
        esperado = {
            "pt_BR": "múltiplas opções de NCM",
            "en_US": "Multiple NCM options",
            "es_UY": "múltiples opciones de NCM",
        }
        try:
            for loc, trecho in esperado.items():
                set_locale(loc)
                self.assertIn(trecho, t("msg_ncm_multiplas_opcoes").format(nome="Rolamento X", alternativas="X"))
                with patch("menu.buscar_ncm", return_value=ambiguos), patch.object(menu.messagebox, "showinfo") as info:
                    menu.FrmProdutos._on_nome_focus_out(ui, None)
                    self.assertEqual(info.call_count, 1)
                    self.assertIn(trecho, info.call_args[0][1])
                self.assertEqual(ui.ent_ncm.get(), "")
        finally:
            set_locale("pt_BR")
        # es-419 resolve para o espanhol do projeto
        self.assertEqual(t("msg_titulo_alternativas_ncm", locale="es-419"), "Alternativas de NCM")


if __name__ == "__main__":
    unittest.main()
