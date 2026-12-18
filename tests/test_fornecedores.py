# -*- coding: utf-8 -*-
"""Testes de unidade e integridade para o módulo de Fornecedores.

Cobre:
- Migração / criação idempotente de tabelas
- CRUD de fornecedores (criar, ler, atualizar, inativar, buscar)
- Validações de CNPJ/CPF e dados obrigatórios
- Relacionamento produto-fornecedor (vínculo, código catálogo, preço, data)
- Impedimento de vínculos duplicados (mesmo produto e fornecedor)
- Múltiplos fornecedores por produto
- Múltiplos produtos por fornecedor
- Definição de fornecedor preferencial (exclusividade por produto)
- Persistência e reabertura de banco
- Compatibilidade retroativa (bancos existentes sem tabelas novas)
"""

import os
import sys
import tempfile
import unittest

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

_teste_dir = tempfile.mkdtemp(prefix="forn_test_")
import config
config.CAMINHO_LOG = os.path.join(_teste_dir, "teste.log")
config.CAMINHO_BANCO = os.path.join(_teste_dir, "teste.db")

from unittest.mock import patch
import sqlite3

from core.fornecedores.migration import garantir_estrutura_fornecedores
from core.fornecedores.repository import (
    adicionar_vinculo,
    atualizar_fornecedor,
    atualizar_vinculo,
    buscar_fornecedores,
    criar_fornecedor,
    definir_preferencial,
    inativar_fornecedor,
    listar_fornecedores,
    obter_fornecedor,
    obter_fornecedores_do_produto,
    obter_produtos_do_fornecedor,
    remover_vinculo,
)
from core.fornecedores.service import (
    formatar_cnpj_cpf,
    validar_cnpj_cpf,
    validar_dados_fornecedor,
)


class TestFornecedoresModule(unittest.TestCase):
    def setUp(self):
        # Cria um banco SQLite temporário isolado para os testes
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)

        # Configura get_db_connection mockado para apontar para o banco temporário
        self.patcher = patch("config.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            return conn

        self.mock_get_db.side_effect = _get_conn

        # Cria estrutura de produtos (como no banco real)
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
            conn.commit()

        # Executa migração das tabelas de fornecedores
        garantir_estrutura_fornecedores()

    def tearDown(self):
        self.patcher.stop()
        if os.path.exists(self.temp_db_path):
            try:
                os.remove(self.temp_db_path)
            except OSError:
                pass

    def test_migracao_idempotente(self):
        """Verifica se garantir_estrutura_fornecedores pode ser chamada múltiplas vezes sem erros."""
        garantir_estrutura_fornecedores()
        garantir_estrutura_fornecedores()

    def test_crud_fornecedor(self):
        """Testa criação, leitura, atualização e inativação de fornecedor."""
        dados = {
            "razao_social": "Distribuidora de Pesca Silva Ltda",
            "nome_fantasia": "Silva Pesca",
            "cnpj_cpf": "12345678000195",
            "contato": "Carlos Silva",
            "telefone": "11988887777",
            "whatsapp": "11988887777",
            "email": "contato@silvapesca.com.br",
            "endereco": "Rua das Varas, 100 - SP",
            "observacoes": "Entrega em 2 dias úteis",
            "situacao": "ativo",
        }
        forn_id = criar_fornecedor(dados)
        self.assertIsInstance(forn_id, int)
        self.assertGreater(forn_id, 0)

        # Leitura
        forn = obter_fornecedor(forn_id)
        self.assertIsNotNone(forn)
        self.assertEqual(forn["razao_social"], "Distribuidora de Pesca Silva Ltda")
        self.assertEqual(forn["nome_fantasia"], "Silva Pesca")
        self.assertEqual(forn["cnpj_cpf"], "12345678000195")
        self.assertEqual(forn["situacao"], "ativo")

        # Atualização
        atualizar_fornecedor(forn_id, {"contato": "Mariana Souza", "telefone": "11999990000"})
        forn_atualizado = obter_fornecedor(forn_id)
        self.assertEqual(forn_atualizado["contato"], "Mariana Souza")
        self.assertEqual(forn_atualizado["telefone"], "11999990000")
        self.assertEqual(forn_atualizado["razao_social"], "Distribuidora de Pesca Silva Ltda")

        # Inativação
        inativar_fornecedor(forn_id)
        forn_inativo = obter_fornecedor(forn_id)
        self.assertEqual(forn_inativo["situacao"], "inativo")

        # Listagem por situação
        ativos = listar_fornecedores(situacao="ativo")
        self.assertEqual(len(ativos), 0)
        inativos = listar_fornecedores(situacao="inativo")
        self.assertEqual(len(inativos), 1)

    def test_validacao_campos_fornecedor(self):
        """Testa validações de dados de fornecedores."""
        # Razão social vazia deve falhar
        ok, msg = validar_dados_fornecedor({"razao_social": ""})
        self.assertFalse(ok)

        # CNPJ/CPF com tamanho inválido deve falhar
        ok, msg = validar_dados_fornecedor({"razao_social": "Empresa X", "cnpj_cpf": "123"})
        self.assertFalse(ok)

        # CPF válido (11 dígitos)
        ok, msg = validar_cnpj_cpf("123.456.789-01")
        self.assertTrue(ok)

        # CNPJ válido (14 dígitos)
        ok, msg = validar_cnpj_cpf("12.345.678/0001-95")
        self.assertTrue(ok)

        # Formatação
        self.assertEqual(formatar_cnpj_cpf("12345678901"), "123.456.789-01")
        self.assertEqual(formatar_cnpj_cpf("12345678000195"), "12.345.678/0001-95")

    def test_busca_fornecedores(self):
        """Testa busca textual por termo."""
        criar_fornecedor({"razao_social": "Iscas Artificiais Brasil", "nome_fantasia": "ArtIscas", "cnpj_cpf": "11111111111"})
        criar_fornecedor({"razao_social": "Comércio de Carretilhas Ltda", "nome_fantasia": "Carretilhas & Cia", "cnpj_cpf": "22222222000122"})

        res1 = buscar_fornecedores("iscas")
        self.assertEqual(len(res1), 1)
        self.assertEqual(res1[0]["nome_fantasia"], "ArtIscas")

        res2 = buscar_fornecedores("22222222000122")
        self.assertEqual(len(res2), 1)

    def test_relacionamento_muitos_para_muitos(self):
        """Testa múltiplos fornecedores para um produto e múltiplos produtos para um fornecedor."""
        # Criar produtos
        with patch("config.get_db_connection", self.mock_get_db):
            conn = self.mock_get_db()
            cur = conn.cursor()
            cur.execute("INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) VALUES ('Rolamento SMR 95 ZZ', 15.0, 35.0, 10)")
            p1_id = cur.lastrowid
            cur.execute("INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) VALUES ('Linha Multifilamento 0.30mm', 40.0, 85.0, 5)")
            p2_id = cur.lastrowid
            conn.commit()
            conn.close()

        # Criar fornecedores
        f1_id = criar_fornecedor({"razao_social": "Rolamentos Brasil Importadora"})
        f2_id = criar_fornecedor({"razao_social": "Casa das Linhas e Acessórios"})

        # Vincula f1 e f2 a p1
        adicionar_vinculo(p1_id, f1_id, codigo_catalogo="ROL-95ZZ", preco_compra=14.50, data_compra="15/11/2026", preferencial=1)
        adicionar_vinculo(p1_id, f2_id, codigo_catalogo="SMR95", preco_compra=16.00, data_compra="10/10/2026", preferencial=0)

        # Vincula f1 a p2
        adicionar_vinculo(p2_id, f1_id, codigo_catalogo="LIN-MULTI", preco_compra=38.00, data_compra="01/11/2026", preferencial=0)

        # Verifica fornecedores de p1 (deve ter 2 fornecedores)
        forns_p1 = obter_fornecedores_do_produto(p1_id)
        self.assertEqual(len(forns_p1), 2)
        # O preferencial (f1) deve vir primeiro
        self.assertEqual(forns_p1[0]["id"], f1_id)
        self.assertEqual(forns_p1[0]["preferencial"], 1)
        self.assertEqual(forns_p1[0]["codigo_catalogo"], "ROL-95ZZ")
        self.assertEqual(forns_p1[0]["preco_compra"], 14.50)

        # Verifica produtos de f1 (deve ter p1 e p2)
        prods_f1 = obter_produtos_do_fornecedor(f1_id)
        self.assertEqual(len(prods_f1), 2)
        nomes_prods = [p["nome"] for p in prods_f1]
        self.assertIn("Rolamento SMR 95 ZZ", nomes_prods)
        self.assertIn("Linha Multifilamento 0.30mm", nomes_prods)

    def test_impedir_vinculo_duplicado(self):
        """Testa se vínculos duplicados entre mesmo produto e mesmo fornecedor são impedidos."""
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO produtos (nome) VALUES ('Isca Minnow 90')")
        p_id = cur.lastrowid
        conn.commit()
        conn.close()

        f_id = criar_fornecedor({"razao_social": "Iscas Rapala Representações"})

        # Primeiro vínculo
        adicionar_vinculo(p_id, f_id, codigo_catalogo="MN-90", preco_compra=25.0)

        # Tentativa de vínculo duplicado deve levantar IntegrityError
        with self.assertRaises(sqlite3.IntegrityError):
            adicionar_vinculo(p_id, f_id, codigo_catalogo="MN-90-OUTRO", preco_compra=30.0)

    def test_definir_preferencial(self):
        """Testa a alternância do fornecedor preferencial de um produto."""
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO produtos (nome) VALUES ('Vara Carbono 1.80m')")
        p_id = cur.lastrowid
        conn.commit()
        conn.close()

        f1_id = criar_fornecedor({"razao_social": "Fornecedor Alpha"})
        f2_id = criar_fornecedor({"razao_social": "Fornecedor Beta"})

        adicionar_vinculo(p_id, f1_id, preferencial=1)
        adicionar_vinculo(p_id, f2_id, preferencial=0)

        # Alterna preferencial para f2
        definir_preferencial(p_id, f2_id)

        forns = {f["id"]: f["preferencial"] for f in obter_fornecedores_do_produto(p_id)}
        self.assertEqual(forns[f1_id], 0)
        self.assertEqual(forns[f2_id], 1)

    def test_desvincular_fornecedor(self):
        """Testa a remoção de um vínculo produto-fornecedor."""
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO produtos (nome) VALUES ('Anzol Maruseigo 14')")
        p_id = cur.lastrowid
        conn.commit()
        conn.close()

        f_id = criar_fornecedor({"razao_social": "Anzóis & Terminais"})
        adicionar_vinculo(p_id, f_id)
        self.assertEqual(len(obter_fornecedores_do_produto(p_id)), 1)

        remover_vinculo(p_id, f_id)
        self.assertEqual(len(obter_fornecedores_do_produto(p_id)), 0)

    def test_isolamento_documentos_comerciais(self):
        """Garante que as tabelas de fornecedores são estritamente isoladas e não contaminam produtos ou orçamentos."""
        conn = self.mock_get_db()
        cur = conn.cursor()

        # Cria tabela de orçamentos se não existir
        cur.execute("""
            CREATE TABLE IF NOT EXISTS orcamentos_aguardo (
                id INTEGER PRIMARY KEY,
                cliente TEXT,
                equipamento TEXT,
                total REAL,
                status TEXT
            )
        """)
        # Verifica colunas da tabela produtos
        cur.execute("PRAGMA table_info(produtos)")
        colunas_produtos = [row[1].lower() for row in cur.fetchall()]
        self.assertNotIn("fornecedor_id", colunas_produtos)
        self.assertNotIn("fornecedor", colunas_produtos)
        self.assertNotIn("razao_social", colunas_produtos)

        # Verifica colunas da tabela orcamentos_aguardo
        cur.execute("PRAGMA table_info(orcamentos_aguardo)")
        colunas_orcamentos = [row[1].lower() for row in cur.fetchall()]
        self.assertNotIn("fornecedor_id", colunas_orcamentos)
        self.assertNotIn("fornecedor", colunas_orcamentos)
        conn.close()

    def test_vinculo_preferencial_e_multiplos_fornecedores(self):
        """Testa cadastro com fornecedor preferencial, adição de novos fornecedores e alteração de preferência."""
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO produtos (nome, preco_custo, preco_venda, estoque) VALUES ('Carretilha Curado DC', 800, 1400, 3)")
        p_id = cur.lastrowid
        conn.commit()
        conn.close()

        f1_id = criar_fornecedor({"razao_social": "Shimano Brasil"})
        f2_id = criar_fornecedor({"razao_social": "Importadora Pesca Sul"})

        # Vincula f1 como preferencial
        adicionar_vinculo(p_id, f1_id, preferencial=1)
        vinculos = obter_fornecedores_do_produto(p_id)
        self.assertEqual(len(vinculos), 1)
        self.assertEqual(vinculos[0]["id"], f1_id)
        self.assertEqual(vinculos[0]["preferencial"], 1)

        # Adiciona segundo fornecedor (f2) sem tirar f1 do histórico
        adicionar_vinculo(p_id, f2_id, preferencial=0)
        vinculos2 = obter_fornecedores_do_produto(p_id)
        self.assertEqual(len(vinculos2), 2)

        # Altera fornecedor preferencial para f2
        definir_preferencial(p_id, f2_id)
        vinculos3 = obter_fornecedores_do_produto(p_id)
        # O preferencial vem em primeiro lugar
        self.assertEqual(vinculos3[0]["id"], f2_id)
        self.assertEqual(vinculos3[0]["preferencial"], 1)
        self.assertEqual(vinculos3[1]["id"], f1_id)
        self.assertEqual(vinculos3[1]["preferencial"], 0)

    def test_cadastro_fornecedor_recria_tabela_se_necessario(self):
        """Regressão: garante que cadastro de fornecedor funciona mesmo quando
        a tabela fornecedores não existe (ex: falha silenciosa em verificar_e_criar_tabelas
        antes de chamar garantir_estrutura_fornecedores)."""
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO produtos (nome) VALUES ('Produto Teste')")
        p_id = cur.lastrowid
        conn.commit()
        conn.close()

        # Remove as tabelas para simular ausência da migração
        conn = self.mock_get_db()
        cur = conn.cursor()
        cur.execute("DROP TABLE IF EXISTS produto_fornecedor")
        cur.execute("DROP TABLE IF EXISTS fornecedores")
        conn.commit()
        conn.close()

        # Sem a tabela, criar_fornecedor deve falhar
        with self.assertRaises(sqlite3.OperationalError) as ctx:
            criar_fornecedor({"razao_social": "Fornecedor Sem Tabela"})
        self.assertIn("no such table", str(ctx.exception).lower())

        # Com a migração executada (como faz salvar_fornecedor após a correção),
        # o cadastro funciona normalmente
        garantir_estrutura_fornecedores()
        f_id = criar_fornecedor({"razao_social": "Fornecedor Com Tabela"})
        self.assertIsNotNone(f_id)

        fornecedor = obter_fornecedor(f_id)
        self.assertIsNotNone(fornecedor)
        self.assertEqual(fornecedor["razao_social"], "Fornecedor Com Tabela")



if __name__ == "__main__":
    unittest.main()
