# -*- coding: utf-8 -*-
"""Testes abrangentes do Assistente Inteligente de NCM - FRS Oficina"""

import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

_teste_dir = tempfile.mkdtemp(prefix="ncm_test_")
import config
config.CAMINHO_LOG = os.path.join(_teste_dir, "teste.log")
config.CAMINHO_BANCO = os.path.join(_teste_dir, "teste.db")

from core.ncm_assistente import (
    _hash_conteudo,
    _ler_cache,
    _validar_hash_tabela,
    buscar_ncm,
    get_ncm_loader,
    NcmTableLoader,
    normalizar_texto_busca,
)
import menu


class TestHelperFunctions(unittest.TestCase):
    """Testes de funções auxiliares e hash."""

    def test_hash_conteudo(self):
        """Testa o cálculo do hash SHA-256."""
        result = _hash_conteudo(b"test")
        self.assertIsInstance(result, str)
        self.assertEqual(len(result), 64)

    def test_normalizar_texto_busca(self):
        """Testa normalização e remoção de acentos/sinônimos."""
        self.assertEqual(normalizar_texto_busca("Rolamento Inox"), "ROLAMENTO INOX")
        self.assertEqual(normalizar_texto_busca("Roloamento Aço Inox"), "ROLAMENTO INOX")
        self.assertEqual(normalizar_texto_busca("Carretilhas"), "CARRETILHA")


class TestNcmTableLoader(unittest.TestCase):
    """Testes da classe NcmTableLoader e cache local."""

    def setUp(self):
        self.loader = NcmTableLoader(force_refresh=False)

    def test_inicializacao_com_cache(self):
        """Verifica se o loader carrega com sucesso a tabela oficial do cache local."""
        self.assertIsInstance(self.loader.tabela, dict)
        self.assertGreater(len(self.loader.tabela), 1000)
        self.assertIn("84821010", self.loader.tabela)

    def test_normalizar_codigo(self):
        """Testa normalização de código NCM para 8 dígitos."""
        self.assertEqual(self.loader._normalizar_codigo("8482.10.10"), "84821010")
        self.assertEqual(self.loader._normalizar_codigo("84821010"), "84821010")
        self.assertIsNone(self.loader._normalizar_codigo("123"))

    def test_cache_integridade(self):
        """Verifica se os dados do cache possuem validação de integridade."""
        dados = _ler_cache()
        self.assertIsNotNone(dados)
        self.assertTrue(_validar_hash_tabela(dados))


class TestPesquisasReaisNcm(unittest.TestCase):
    """Testa os três casos obrigatórios da ETAPA 5."""

    def setUp(self):
        self.loader = get_ncm_loader()

    def test_caso_1_rolamento_smr_95_zz(self):
        """1. Rolamento SMR 95 ZZ -> deve identificar 8482.10.10 com blindagem de aço ZZ."""
        resultados = buscar_ncm("Rolamento SMR 95 ZZ", permitir_multiplo=True, modo="inteligente")
        self.assertTrue(len(resultados) >= 1)
        primeiro = resultados[0]
        self.assertEqual(primeiro["codigo"], "84821010")
        self.assertIn("8482.10.10", primeiro["codigo_formatado"])
        self.assertGreaterEqual(primeiro["confianca"], 0.8)
        self.assertIn("ZZ", primeiro["descricao"])
        self.assertIn("Blindagem", primeiro["descricao"])
        # Verifica se há alternativas seguras retornadas
        codigos = [r["codigo"] for r in resultados]
        self.assertIn("84821090", codigos)

    def test_caso_2_rolamento_smr_95_2rs(self):
        """2. Rolamento SMR 95 2RS -> deve identificar 8482.10.10 com vedação de borracha 2RS."""
        resultados = buscar_ncm("Rolamento SMR 95 2RS", permitir_multiplo=True, modo="inteligente")
        self.assertTrue(len(resultados) >= 1)
        primeiro = resultados[0]
        self.assertEqual(primeiro["codigo"], "84821010")
        self.assertGreaterEqual(primeiro["confianca"], 0.8)
        self.assertIn("2RS", primeiro["descricao"])
        self.assertIn("Vedação", primeiro["descricao"])
        # Distinção entre ZZ e 2RS
        self.assertNotIn("Blindagem", primeiro["descricao"])

    def test_caso_3_rolamento_inox_smr_95(self):
        """3. Rolamento inox SMR 95 -> deve identificar 8482.10.10 com especificação Inox."""
        resultados = buscar_ncm("Rolamento inox SMR 95", permitir_multiplo=True, modo="inteligente")
        self.assertTrue(len(resultados) >= 1)
        primeiro = resultados[0]
        self.assertEqual(primeiro["codigo"], "84821010")
        self.assertGreaterEqual(primeiro["confianca"], 0.8)
        self.assertIn("Inox", primeiro["descricao"])

    def test_distincao_clara_zz_vs_2rs(self):
        """Verifica a distinção estrita entre blindagem metálica (ZZ) e vedação plástica/borracha (2RS)."""
        res_zz = buscar_ncm("Rolamento SMR 95 ZZ")[0]
        res_2rs = buscar_ncm("Rolamento SMR 95 2RS")[0]
        self.assertNotEqual(res_zz["descricao"], res_2rs["descricao"])
        self.assertIn("ZZ", res_zz["detalhes"])
        self.assertIn("2RS", res_2rs["detalhes"])


class TestFluxoUiFocusOut(unittest.TestCase):
    """Testa o evento FocusOut e interação com FrmProdutos."""

    class MockEntry:
        def __init__(self, valor=""):
            self._valor = str(valor)

        def get(self):
            return self._valor

        def delete(self, *_args):
            self._valor = ""

        def insert(self, _idx, valor):
            self._valor = str(valor)

    def setUp(self):
        self.ui = SimpleNamespace(
            ent_nome=self.MockEntry(),
            ent_ncm=self.MockEntry(),
            after_calls=[],
        )
        self.ui.after = lambda ms, fn: fn()
        self.ui._buscar_ncm_em_segundo_produto = lambda nome: menu.FrmProdutos._buscar_ncm_em_segundo_produto(self.ui, nome)

    def test_focus_out_com_ncm_vazio_preenche_automaticamente_sem_confirmacao(self):
        """FocusOut em produto sem NCM com correspondência única confiável preenche direto sem confirmação."""
        self.ui.ent_nome.insert(0, "Rolamento SMR 95 ZZ")
        self.ui.ent_ncm.delete(0, "end")

        with patch.object(menu.messagebox, "askyesno") as mock_ask, patch.object(
            menu.messagebox, "showinfo"
        ) as mock_info:
            menu.FrmProdutos._on_nome_focus_out(self.ui, None)
            mock_ask.assert_not_called()
            mock_info.assert_not_called()
            self.assertEqual(self.ui.ent_ncm.get(), "84821010")

    def test_focus_out_preserva_ncm_manual(self):
        """Se o campo NCM já estiver preenchido manualmente, não sobrescreve nem abre diálogo."""
        self.ui.ent_nome.insert(0, "Rolamento SMR 95 ZZ")
        self.ui.ent_ncm.insert(0, "11223344")

        with patch.object(menu.messagebox, "askyesno") as mock_ask, patch.object(
            menu.messagebox, "showinfo"
        ) as mock_info:
            menu.FrmProdutos._on_nome_focus_out(self.ui, None)
            mock_ask.assert_not_called()
            mock_info.assert_not_called()
            self.assertEqual(self.ui.ent_ncm.get(), "11223344")

    def test_focus_out_multiplas_opcoes_ou_baixa_confianca_apresenta_alternativas(self):
        """Múltiplas opções ou baixa confiança não preenche e apresenta alternativas para o operador."""
        self.ui.ent_nome.insert(0, "Item Desconhecido Xpto")
        self.ui.ent_ncm.delete(0, "end")

        # Mock de busca retornando 2 opções de baixa confiança
        mock_resultados = [
            {"codigo": "12345678", "codigo_formatado": "1234.56.78", "descricao": "Opção A", "confianca": 0.5},
            {"codigo": "87654321", "codigo_formatado": "8765.43.21", "descricao": "Opção B", "confianca": 0.4},
        ]

        with patch("menu.buscar_ncm", return_value=mock_resultados), patch.object(
            menu.messagebox, "showinfo"
        ) as mock_info, patch.object(menu.messagebox, "askyesno") as mock_ask:
            menu.FrmProdutos._on_nome_focus_out(self.ui, None)
            mock_ask.assert_not_called()
            mock_info.assert_called_once()
            self.assertEqual(self.ui.ent_ncm.get(), "")


if __name__ == "__main__":
    unittest.main()
