# -*- coding: utf-8 -*-
"""Fase Estoque — Editar produto, Fornecedores no Estoque e isolamento comercial.

Cobre os itens 1-13 da etapa: CRUD de fornecedor, associação (existente e
imediata), M:N, preferencial exclusivo, edição sem duplicação, preservação
de NCM manual (confiança >= 0,8 só com correspondência única), layout sem
botões cortados, isolamento dos documentos comerciais, migração aditiva em
banco anterior, i18n pt_BR/en_US/es-419 e regressões de Estoque/NCM.
"""

import ast
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)
RAIZ = sys_path

_teste_dir = tempfile.mkdtemp(prefix="estoque_fase_")
import config  # noqa: E402

config.CAMINHO_BANCO = os.path.join(_teste_dir, "teste.db")
config.CAMINHO_LOG = os.path.join(_teste_dir, "teste.log")

import menu  # noqa: E402,F401
from core.fornecedores.migration import garantir_estrutura_fornecedores  # noqa: E402
from core.fornecedores.repository import (  # noqa: E402
    adicionar_vinculo,
    atualizar_fornecedor,
    criar_fornecedor,
    definir_preferencial,
    obter_fornecedor,
    obter_fornecedores_do_produto,
    obter_produtos_do_fornecedor,
    remover_vinculo,
)
from core.fornecedores.service import validar_dados_fornecedor  # noqa: E402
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
    def __init__(self, valores=(1, "CARRETILHA MARLIN"), selecao=("item",)):
        self._valores = valores
        self._selecao = selecao
        self.itens = []

    def get_children(self):
        return tuple(range(len(self.itens)))

    def delete(self, item):
        self.itens.pop(item)

    def insert(self, _pai, _onde, values):
        self.itens.append(values)

    def selection(self):
        return self._selecao

    def item(self, _item, opcao):
        return self._valores if opcao == "values" else {"values": self._valores}

    def selection_remove(self, *_items):
        return None


def _ui_estoque(tabela=None, colunas_fiscais=True):
    ui = SimpleNamespace(
        tabela=tabela or TabelaFake(),
        _produto_em_edicao=None,
        _reforma_visivel=False,
        _colunas_produtos=MethodType(menu.FrmProdutos._colunas_produtos, SimpleNamespace()),
        carregar_dados=Mock(),
        _alternar_painel_reforma_tributaria=Mock(),
        master=SimpleNamespace(role="ADMIN"),
        role="ADMIN",
    )
    for campo in (
        "ent_nome", "ent_compat", "ent_ncm", "ent_custo", "ent_margem",
        "ent_venda", "ent_qtd", "ent_qtd_min", "ent_aliquota_ibs",
        "ent_aliquota_cbs", "ent_valor_ibs", "ent_valor_cbs", "ent_reforma_json",
        "ent_busca_estoque",
    ):
        setattr(ui, campo, Campo())
    ui.ent_qtd_min.valor = "3"
    return ui


class TestFornecedoresEstoqueFase(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self.patcher = patch("config.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            return conn

        self.mock_get_db.side_effect = _get_conn
        self._get_conn = _get_conn
        with _get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS produtos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL,
                    preco_custo REAL DEFAULT 0,
                    preco_venda REAL DEFAULT 0,
                    estoque INTEGER DEFAULT 0,
                    ncm VARCHAR(8),
                    compatibilidade TEXT,
                    quantidade_minima INTEGER DEFAULT 3
                )
            """)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS orcamentos_aguardo ("
                "id INTEGER PRIMARY KEY, cliente TEXT, equipamento TEXT, total REAL, status TEXT)"
            )
            conn.commit()
        garantir_estrutura_fornecedores()

    def tearDown(self):
        self.patcher.stop()
        try:
            os.remove(self.temp_db_path)
        except OSError:
            pass

    def _produto(self, nome="CARRETILHA MARLIN"):
        with self._get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO produtos (nome, preco_custo, preco_venda, estoque, ncm) VALUES (?, 100, 150, 4, '87654321')",
                (nome,),
            )
            conn.commit()
            return cur.lastrowid

    # 1. Cadastro de fornecedor (todos os campos)
    def test_01_cadastro_fornecedor_completo(self):
        fid = criar_fornecedor({
            "razao_social": "Distribuidora Silva Ltda",
            "nome_fantasia": "Silva Pesca",
            "cnpj_cpf": "12345678000195",
            "contato": "Carlos Silva",
            "telefone": "1133334444",
            "whatsapp": "11988887777",
            "email": "contato@silvapesca.com.br",
            "endereco": "Rua das Varas, 100 - SP",
            "observacoes": "Entrega em 2 dias",
            "situacao": "ativo",
        })
        dados = obter_fornecedor(fid)
        self.assertEqual(dados["endereco"], "Rua das Varas, 100 - SP")
        self.assertEqual(dados["observacoes"], "Entrega em 2 dias")
        self.assertEqual(dados["whatsapp"], "11988887777")
        self.assertGreater(fid, 0)

    # 2. Edição de fornecedor sem duplicar
    def test_02_edicao_fornecedor_preserva_id(self):
        fid = criar_fornecedor({"razao_social": "Fornecedor X", "situacao": "ativo"})
        atualizar_fornecedor(fid, {"contato": "Nova Pessoa", "situacao": "inativo"})
        dados = obter_fornecedor(fid)
        self.assertEqual(dados["id"], fid)
        self.assertEqual(dados["contato"], "Nova Pessoa")
        self.assertEqual(dados["situacao"], "inativo")
        with self._get_conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM fornecedores").fetchone()[0]
        self.assertEqual(total, 1)

    # 3. Associar existente + preferencial exclusivo também via adicionar_vinculo(1)
    def test_03_associar_existente_e_preferencial_exclusivo(self):
        pid = self._produto()
        f1 = criar_fornecedor({"razao_social": "Alpha"})
        f2 = criar_fornecedor({"razao_social": "Beta"})
        adicionar_vinculo(pid, f1, preferencial=1)
        adicionar_vinculo(pid, f2, preferencial=1)
        prefs = {v["id"]: v["preferencial"] for v in obter_fornecedores_do_produto(pid)}
        self.assertEqual(prefs[f1], 0)
        self.assertEqual(prefs[f2], 1)

    # 4. Cadastro imediato e associação ao produto (fluxo do diálogo)
    def test_04_cadastro_imediato_e_associacao(self):
        pid = self._produto()
        fid = criar_fornecedor({"razao_social": "Novo Imediato", "endereco": "Av. Central, 10"})
        adicionar_vinculo(pid, fid, codigo_catalogo="ROL-95ZZ", preco_compra=14.5, data_compra="15/11/2026")
        vinculos = obter_fornecedores_do_produto(pid)
        self.assertEqual(len(vinculos), 1)
        self.assertEqual(vinculos[0]["codigo_catalogo"], "ROL-95ZZ")
        self.assertEqual(vinculos[0]["preco_compra"], 14.5)

    # 5. Um fornecedor, vários produtos
    def test_05_um_fornecedor_varios_produtos(self):
        p1 = self._produto("PRODUTO UM")
        p2 = self._produto("PRODUTO DOIS")
        fid = criar_fornecedor({"razao_social": "Multi Produtos"})
        adicionar_vinculo(p1, fid)
        adicionar_vinculo(p2, fid)
        self.assertEqual(len(obter_produtos_do_fornecedor(fid)), 2)

    # 6+7. Vários fornecedores por produto e definição de preferencial
    def test_06_varios_fornecedores_e_preferencial(self):
        pid = self._produto()
        f1 = criar_fornecedor({"razao_social": "Forn Um"})
        f2 = criar_fornecedor({"razao_social": "Forn Dois"})
        adicionar_vinculo(pid, f1, preferencial=1)
        adicionar_vinculo(pid, f2)
        self.assertEqual(len(obter_fornecedores_do_produto(pid)), 2)
        definir_preferencial(pid, f2)
        ordem = obter_fornecedores_do_produto(pid)
        self.assertEqual(ordem[0]["id"], f2)
        self.assertEqual(ordem[0]["preferencial"], 1)

    # Desvincular preserva o cadastro geral do fornecedor
    def test_desvincular_preserva_cadastro_geral(self):
        pid = self._produto()
        fid = criar_fornecedor({"razao_social": "Permanente"})
        adicionar_vinculo(pid, fid)
        remover_vinculo(pid, fid)
        self.assertEqual(obter_fornecedores_do_produto(pid), [])
        self.assertIsNotNone(obter_fornecedor(fid))

    # 11. Isolamento: nome comercial intacto e nenhuma coluna de fornecedor
    def test_11_isolamento_nome_e_colunas(self):
        pid = self._produto("CARRETILHA MARLIN")
        fid = criar_fornecedor({"razao_social": "Fornecedor Secreto Ltda"})
        adicionar_vinculo(pid, fid)
        with self._get_conn() as conn:
            nome = conn.execute("SELECT nome FROM produtos WHERE id = ?", (pid,)).fetchone()[0]
            cols_prod = {r[1].lower() for r in conn.execute("PRAGMA table_info(produtos)").fetchall()}
            cols_orc = {r[1].lower() for r in conn.execute("PRAGMA table_info(orcamentos_aguardo)").fetchall()}
        self.assertEqual(nome, "CARRETILHA MARLIN")
        self.assertTrue(cols_prod.isdisjoint({"fornecedor", "fornecedor_id", "razao_social"}))
        self.assertTrue(cols_orc.isdisjoint({"fornecedor", "fornecedor_id", "razao_social"}))

    # 11b. Isolamento: módulos comerciais não importam o vínculo de fornecedores
    def test_11b_fontes_comerciais_sem_vinculo_fornecedor(self):
        for arquivo in ("pdv.py", "util_recibo.py", "tela_os.py", "gestao_os.py"):
            caminho = os.path.join(RAIZ, arquivo)
            if not os.path.exists(caminho):
                continue
            fonte = open(caminho, encoding="utf-8", errors="ignore").read()
            self.assertNotIn("produto_fornecedor", fonte, arquivo)
            self.assertNotIn("FrmFornecedoresProduto", fonte, arquivo)

    # 12. Migração aditiva em banco anterior (tabelas com menos colunas)
    def test_12_migracao_aditiva_banco_anterior(self):
        with self._get_conn() as conn:
            conn.execute("DROP TABLE IF EXISTS produto_fornecedor")
            conn.execute("DROP TABLE IF EXISTS fornecedores")
            conn.execute(
                "CREATE TABLE fornecedores (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "razao_social TEXT NOT NULL, situacao TEXT NOT NULL DEFAULT 'ativo')"
            )
            conn.execute(
                "INSERT INTO fornecedores (razao_social) VALUES ('Fornecedor Legado')"
            )
            conn.execute(
                "CREATE TABLE produto_fornecedor (produto_id INTEGER NOT NULL, "
                "fornecedor_id INTEGER NOT NULL, preferencial INTEGER DEFAULT 0, "
                "PRIMARY KEY (produto_id, fornecedor_id))"
            )
            conn.commit()
        garantir_estrutura_fornecedores()
        garantir_estrutura_fornecedores()  # idempotente
        with self._get_conn() as conn:
            cols = {r[1].lower() for r in conn.execute("PRAGMA table_info(fornecedores)").fetchall()}
            legado = conn.execute("SELECT razao_social FROM fornecedores").fetchone()[0]
        self.assertTrue({"endereco", "observacoes", "whatsapp", "email"} <= cols)
        self.assertEqual(legado, "Fornecedor Legado")
        fid = criar_fornecedor({"razao_social": "Pós-Migração", "endereco": "Rua Nova, 1"})
        self.assertEqual(obter_fornecedor(fid)["endereco"], "Rua Nova, 1")


class TestEstoqueUiFase(unittest.TestCase):
    def _banco_produtos(self, fiscais=True):
        conn = sqlite3.connect(":memory:")
        if fiscais:
            conn.execute("""
                CREATE TABLE produtos (
                    id INTEGER PRIMARY KEY, nome TEXT, preco_custo REAL,
                    preco_venda REAL, estoque INTEGER, ncm TEXT,
                    compatibilidade TEXT, quantidade_minima INTEGER,
                    aliquota_ibs REAL, aliquota_cbs REAL, valor_ibs REAL,
                    valor_cbs REAL, reforma_tributaria_json TEXT
                )""")
            conn.execute(
                "INSERT INTO produtos VALUES (1, 'CARRETILHA MARLIN', 100, 150, 4, "
                "'87654321', 'PESCA', 5, 0.1, 0.2, 1.5, 3, '{\"origem\":\"teste\"}')"
            )
        else:
            conn.execute("""
                CREATE TABLE produtos (
                    id INTEGER PRIMARY KEY, nome TEXT, preco_custo REAL,
                    preco_venda REAL, estoque INTEGER, ncm TEXT,
                    compatibilidade TEXT, quantidade_minima INTEGER
                )""")
            conn.execute(
                "INSERT INTO produtos VALUES (1, 'ISCA ANTIGA', 50, 80, 7, '12345678', 'BARCO', 2)"
            )
        conn.commit()
        return conn

    # 8. Edição sem duplicação, preservando código/estoque/preço/NCM
    def test_08_editar_sem_duplicar_e_preserva_dados(self):
        conn = self._banco_produtos(fiscais=True)
        ui = _ui_estoque()
        with patch.object(menu, "get_db_connection", return_value=conn), patch.object(menu.messagebox, "showwarning"):
            menu.FrmProdutos.editar_produto(ui)
        self.assertEqual(ui._produto_em_edicao, 1)
        self.assertEqual(ui.ent_ncm.get(), "87654321")
        ui.ent_nome.valor = "CARRETILHA MARLIN PRO"
        with patch.object(menu, "get_db_connection", return_value=conn), patch.object(
            menu, "garantir_estrutura_reforma_tributaria"
        ), patch.object(menu.messagebox, "showinfo"), patch.object(menu.messagebox, "showerror"):
            menu.FrmProdutos.salvar_produto(ui)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM produtos").fetchone()[0], 1)
        row = conn.execute(
            "SELECT nome, preco_custo, preco_venda, estoque, ncm, compatibilidade, quantidade_minima FROM produtos WHERE id = 1"
        ).fetchone()
        self.assertEqual(row, ("CARRETILHA MARLIN PRO", 100.0, 150.0, 4, "87654321", "PESCA", 5))
        conn.close()

    # 8b. Editar em banco antigo sem colunas fiscais não quebra
    def test_08b_editar_banco_antigo_sem_fiscais(self):
        conn = self._banco_produtos(fiscais=False)
        ui = _ui_estoque()
        with patch.object(menu, "get_db_connection", return_value=conn), patch.object(menu.messagebox, "showwarning"):
            menu.FrmProdutos.editar_produto(ui)
        self.assertEqual(ui._produto_em_edicao, 1)
        self.assertEqual(ui.ent_ncm.get(), "12345678")
        ui.ent_nome.valor = "ISCA ANTIGA NOVA"
        with patch.object(menu, "get_db_connection", return_value=conn), patch.object(
            menu, "garantir_estrutura_reforma_tributaria"
        ), patch.object(menu.messagebox, "showinfo"), patch.object(menu.messagebox, "showerror"):
            menu.FrmProdutos.salvar_produto(ui)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM produtos").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT nome FROM produtos").fetchone()[0], "ISCA ANTIGA NOVA")
        conn.close()

    # 9. NCM manual nunca sobrescrito; ambíguo não preenche automaticamente
    def test_09_ncm_manual_preservado_e_ambiguo_nao_preenche(self):
        ui = SimpleNamespace(ent_nome=Campo("Rolamento SMR 95 ZZ"), ent_ncm=Campo("11223344"))
        ui._buscar_ncm_em_segundo_produto = lambda nome: menu.FrmProdutos._buscar_ncm_em_segundo_produto(ui, nome)
        with patch("menu.buscar_ncm", return_value=[{"codigo": "84821010", "codigo_formatado": "8482.10.10", "descricao": "Rolamento", "confianca": 0.95}]), \
                patch.object(menu.messagebox, "showinfo") as info:
            menu.FrmProdutos._on_nome_focus_out(ui, None)
            self.assertEqual(ui.ent_ncm.get(), "11223344")
            info.assert_not_called()

        ui.ent_ncm.valor = ""
        ambiguos = [
            {"codigo": "11111111", "codigo_formatado": "1111.11.11", "descricao": "Opção A", "confianca": 0.9},
            {"codigo": "22222222", "codigo_formatado": "2222.22.22", "descricao": "Opção B", "confianca": 0.85},
        ]
        with patch("menu.buscar_ncm", return_value=ambiguos), patch.object(menu.messagebox, "showinfo") as info:
            menu.FrmProdutos._on_nome_focus_out(ui, None)
            self.assertEqual(ui.ent_ncm.get(), "")
            info.assert_called_once()

    # 10. Layout aprovado: pesquisa compacta + todas as ações na barra superior
    def test_10_layout_acoes_visiveis_e_sem_fornecedor_na_lateral(self):
        fonte = open(os.path.join(RAIZ, "menu.py"), encoding="utf-8").read()
        arvore = ast.parse(fonte)
        seg_init = None
        seg_sidebar = None
        for node in ast.walk(arvore):
            if isinstance(node, ast.FunctionDef) and node.name == "__init__":
                seg = ast.get_source_segment(fonte, node) or ""
                if "self.ent_busca_estoque" in seg and "btn_fornecedores" in seg:
                    seg_init = seg
            if isinstance(node, ast.FunctionDef) and node.name == "_reconstruir_botoes_menu":
                seg_sidebar = ast.get_source_segment(fonte, node) or ""
        self.assertIsNotNone(seg_init)
        self.assertNotIn("column=12", seg_init)
        self.assertIn("f_topo", seg_init)
        self.assertNotIn("f_acoes", seg_init)
        self.assertIn("self.btn_editar", seg_init)
        self.assertIn("self.btn_fornecedores", seg_init)
        self.assertIn("self.btn_buscar", seg_init)
        self.assertIn("grid_columnconfigure", seg_init)
        # Pesquisa reduzida (200 px, sem expand) e nome do produto mais largo.
        self.assertIn('self.ent_busca_estoque.pack(side="left", padx=(8, 4), pady=8)', seg_init)
        self.assertIn('placeholder_text=t("ui_nome_do_produto"), width=520', seg_init)
        # Ordem obrigatória: pesquisa/Buscar/ações criados na barra superior,
        # antes dos campos de cadastro (ent_nome em f_inputs).
        ordem = [seg_init.index(m) for m in (
            "self.ent_busca_estoque", "self.btn_buscar", "self.btn_editar",
            "self.btn_salvar", "self.btn_novo", "self.btn_fornecedores",
            "self.btn_excluir", "self.ent_nome",
        )]
        self.assertEqual(ordem, sorted(ordem))
        self.assertIsNotNone(seg_sidebar)
        self.assertNotIn("fornecedor", seg_sidebar.lower())

    # Limpar (Novo) cancela edição sem apagar o registro
    def test_limpar_formulario_cancela_edicao(self):
        ui = _ui_estoque()
        ui._produto_em_edicao = 1
        ui.ent_nome.valor = "RASCUNHO"
        menu.FrmProdutos._limpar_formulario_produto(ui)
        self.assertIsNone(ui._produto_em_edicao)
        self.assertEqual(ui.ent_nome.get(), "")
        self.assertEqual(ui.ent_qtd_min.get(), "3")

    # Fornecedores: sem seleção avisa; em edição usa o produto em edição
    def test_abrir_fornecedores_fluxos(self):
        ui = _ui_estoque(tabela=TabelaFake(selecao=()))
        ui._produto_em_edicao = None
        with patch.object(menu, "FrmFornecedoresProduto") as abre, patch.object(menu.messagebox, "showwarning") as aviso:
            menu.FrmProdutos.abrir_fornecedores_produto(ui)
            aviso.assert_called_once()
            abre.assert_not_called()

        ui._produto_em_edicao = 7
        ui.ent_nome.valor = "PRODUTO EM EDICAO"
        with patch.object(menu, "FrmFornecedoresProduto") as abre, patch.object(
            menu, "garantir_estrutura_fornecedores"
        ):
            menu.FrmProdutos.abrir_fornecedores_produto(ui)
            abre.assert_called_once()
            self.assertEqual(abre.call_args.kwargs["produto_id"], 7)


class TestI18nEstoqueFase(unittest.TestCase):
    CHAVES = [
        "estoque_titulo", "btn_novo", "btn_editar", "btn_fornecedores",
        "estoque_status_nenhum", "estoque_status_selecionado", "estoque_status_editando",
        "estoque_msg_selecione_editar", "estoque_msg_selecione_fornecedores",
        "estoque_msg_salvo", "estoque_tit_atencao", "estoque_tit_sucesso", "estoque_tit_erro",
        "forn_titulo_gestao", "forn_buscar_placeholder", "forn_btn_inativar",
        "forn_situacao_ativo", "forn_situacao_inativo", "forn_col_razao_social",
        "forn_prod_titulo", "forn_prod_cabecalho", "forn_btn_vincular",
        "forn_btn_preferencial", "forn_btn_desvincular", "forn_btn_gestao_geral",
        "forn_novo_titulo", "forn_lbl_endereco", "forn_lbl_observacoes", "forn_lbl_situacao",
        "forn_btn_salvar_vincular", "forn_msg_razao_obrigatoria", "forn_msg_cnpj_invalido",
        "forn_msg_cadastrado_vinculado", "forn_msg_preco_invalido",
    ]

    def test_chaves_nos_tres_idiomas(self):
        for loc in ("pt_BR", "en_US", "es_UY"):
            dados = json.load(open(os.path.join(RAIZ, "locales", f"{loc}.json"), encoding="utf-8"))
            for chave in self.CHAVES:
                self.assertTrue(dados.get(chave), f"{loc}:{chave} ausente/vazia")

    def test_traducoes_diferem_e_es419_resolve(self):
        self.assertEqual(t("btn_novo", locale="pt_BR"), "Novo")
        self.assertEqual(t("btn_novo", locale="en_US"), "New")
        # es-419 (América Latina) resolve para o espanhol do projeto (es_UY)
        self.assertEqual(t("btn_novo", locale="es-419"), "Nuevo")
        self.assertEqual(t("forn_titulo_gestao", locale="en_US"), "Supplier Management")

    def test_validacao_fornecedor_localizada(self):
        try:
            set_locale("en_US")
            ok, msg = validar_dados_fornecedor({"razao_social": ""})
            self.assertFalse(ok)
            self.assertEqual(msg, "Legal name is required.")
            set_locale("es_UY")
            ok_es, msg_es = validar_dados_fornecedor({"razao_social": ""})
            self.assertFalse(ok_es)
            self.assertEqual(msg_es, "La razón social es obligatoria.")
        finally:
            set_locale("pt_BR")


if __name__ == "__main__":
    unittest.main()
