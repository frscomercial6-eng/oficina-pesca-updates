# -*- coding: utf-8 -*-
"""Testes do núcleo de conteúdo dos envios (Etapa 5D.5.3.1).

Funções puras; não acessam banco.
"""

import os
import sys
import unittest

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.conteudo import (
    DOC_INSUFICIENTE,
    extrair_conteudo_envio,
)


def _os(itens, **extra):
    base = {"os": {"id": 1, "valor_total": 999.0}, "itens": itens}
    base.update(extra)
    return base


class TestExtrairConteudo(unittest.TestCase):
    def test_lista_de_listas(self):
        r = extrair_conteudo_envio(_os([["Motor", "1", "100", "100", "AGUARDANDO"]]))
        self.assertEqual(len(r["itens"]), 1)
        self.assertEqual(r["itens"][0]["nome"], "Motor")
        self.assertEqual(r["itens"][0]["quantidade"], 1)
        self.assertEqual(r["itens"][0]["valor_unitario"], 100.0)

    def test_lista_de_dicionarios(self):
        itens = [{"nome_produto": "Rolamento", "quantidade": 2,
                  "preco_unitario": 10, "total_item": 20}]
        r = extrair_conteudo_envio(_os(itens))
        self.assertEqual(r["itens"][0]["nome"], "Rolamento")
        self.assertEqual(r["itens"][0]["quantidade"], 2)

    def test_aliases_conhecidos(self):
        itens = [{"descricao": "X", "qtd": "3", "unitario": "5,50"}]
        r = extrair_conteudo_envio(_os(itens))
        self.assertEqual(r["itens"][0]["nome"], "X")
        self.assertEqual(r["itens"][0]["quantidade"], 3)
        self.assertEqual(r["itens"][0]["valor_unitario"], 5.5)

    def test_descricoes_repetidas_refs_distintas(self):
        itens = [["Igual", "1", "10", "10"], ["Igual", "1", "10", "10"]]
        r = extrair_conteudo_envio(_os(itens))
        self.assertEqual(r["itens"][0]["ref"], "item-0")
        self.assertEqual(r["itens"][1]["ref"], "item-1")
        r2 = extrair_conteudo_envio(_os(itens), itens_selecionados={"item-1"})
        self.assertEqual(r2["selecionados"], ["item-1"])
        self.assertEqual(r2["itens_conteudo"][0]["nome"], "Igual")

    def test_nenhum_item_selecionado(self):
        r = extrair_conteudo_envio(_os([["A", "1", "10", "10"]]))
        self.assertEqual(r["selecionados"], [])
        self.assertEqual(r["itens_conteudo"], [])
        self.assertIn("Selecione explicitamente", " ".join(r["pendencias"]))

    def test_selecao_explicita(self):
        itens = [["A", "1", "10", "10"], ["B", "1", "20", "20"]]
        r = extrair_conteudo_envio(_os(itens), itens_selecionados={"item-0"})
        self.assertEqual(r["selecionados"], ["item-0"])
        self.assertEqual(r["nao_selecionados"], ["item-1"])
        self.assertEqual(len(r["itens_conteudo"]), 1)
        self.assertEqual(r["itens_conteudo"][0]["nome"], "A")

    def test_reprovado_nao_selecionavel(self):
        itens = [["A", "1", "10", "10", "REPROVADO"]]
        r = extrair_conteudo_envio(_os(itens), itens_selecionados={"item-0"})
        self.assertEqual(r["reprovados"], ["item-0"])
        self.assertEqual(r["itens_conteudo"], [])

    def test_quantidade_invalida(self):
        for qtd in ("0", "-1", "abc", ""):
            r = extrair_conteudo_envio(_os([["A", qtd, "10", "10"]]))
            self.assertIn("item-0", r["invalidos"])

    def test_valor_unitario_ausente_zero_invalido(self):
        casos = [
            ["A", "1"],                 # unitário ausente
            ["A", "1", 0, "10"],        # zero
            ["A", "1", "abc", "10"],    # inválido
            ["A", "1", -5, "10"],       # negativo
        ]
        for item in casos:
            r = extrair_conteudo_envio(_os([item]))
            self.assertIn("item-0", r["invalidos"], f"item={item!r}")

    def test_ausencia_itens_detalhes(self):
        r = extrair_conteudo_envio({"os": {"id": 1}})
        self.assertEqual(r["itens"], [])
        self.assertIn("Nenhum item encontrado", " ".join(r["pendencias"]))

    def test_json_invalido(self):
        r = extrair_conteudo_envio({"os": {"itens_detalhes": "{nao json"}})
        self.assertEqual(r["itens"], [])

    def test_nao_usa_valor_total(self):
        r = extrair_conteudo_envio(_os([["A", "1", "10", "10"]]),
                                   itens_selecionados={"item-0"})
        self.assertIsNone(r["valor_declarado"])

    def test_nao_classifica_produto_servico(self):
        r = extrair_conteudo_envio(_os([["Mao de obra", "1", "50", "50"]]),
                                   itens_selecionados={"item-0"})
        # Não há campo de tipo; a decisão é do chamador.
        self.assertNotIn("tipo", r["itens"][0])
        self.assertEqual(len(r["itens_conteudo"]), 1)

    def test_nao_classifica_nf_declaracao(self):
        r = extrair_conteudo_envio(_os([["A", "1", "10", "10"]]),
                                   itens_selecionados={"item-0"})
        self.assertEqual(r["situacao_documental"], DOC_INSUFICIENTE)

    def test_itens_independe_de_volumes(self):
        itens = [["A", "1", "10", "10"], ["B", "1", "20", "20"]]
        r = extrair_conteudo_envio(_os(itens), itens_selecionados={"item-0", "item-1"})
        self.assertEqual(len(r["itens_conteudo"]), 2)
        self.assertNotIn("volumes", r)

    def test_compatibilidade_obter_os_para_logistica(self):
        # Formato real: {"os": {...}, "itens": [...], "cliente_endereco": "", "envios": []}
        os_resultado = {
            "os": {"id": 7, "valor_total": 500.0, "itens_detalhes": "[]"},
            "cliente_endereco": "",
            "itens": [["Peça", "1", "200", "200", "AGUARDANDO"]],
            "envios": [],
        }
        r = extrair_conteudo_envio(os_resultado, itens_selecionados={"item-0"})
        self.assertEqual(r["itens_conteudo"][0]["nome"], "Peça")
        self.assertIsNone(r["valor_declarado"])

    def test_quantidade_inteira_valida(self):
        for qtd in (2, 2.0, "2"):
            r = extrair_conteudo_envio(_os([["A", qtd, "10", "20"]]))
            self.assertNotIn("item-0", r["invalidos"], f"qtd={qtd!r}")
            self.assertEqual(r["itens"][0]["quantidade"], 2)

    def test_quantidade_fracionaria_numerica(self):
        r = extrair_conteudo_envio(_os([["A", 1.5, "10", "15"]]))
        self.assertIn("item-0", r["invalidos"])

    def test_quantidade_fracionaria_texto(self):
        r = extrair_conteudo_envio(_os([["A", "1,5", "10", "15"]]))
        self.assertIn("item-0", r["invalidos"])

    def test_valores_extremos_overflow(self):
        r = extrair_conteudo_envio(_os([["A", 10 ** 10000, "10", "10"]]))
        self.assertIn("item-0", r["invalidos"])

    def test_referencia_inexistente(self):
        r = extrair_conteudo_envio(_os([["A", "1", "10", "10"]]),
                                   itens_selecionados={"item-9"})
        self.assertEqual(r["itens_conteudo"], [])
        self.assertTrue(any("inexistentes" in p for p in r["pendencias"]))

    def test_selecao_mista_valida_e_inexistente(self):
        itens = [["A", "1", "10", "10"], ["B", "1", "20", "20"]]
        r = extrair_conteudo_envio(_os(itens),
                                   itens_selecionados={"item-0", "item-9"})
        self.assertEqual(r["selecionados"], ["item-0"])
        self.assertEqual(len(r["itens_conteudo"]), 1)
        self.assertTrue(any("inexistentes" in p for p in r["pendencias"]))

    def test_referencia_inexistente_nao_altera_aceitos(self):
        itens = [["A", "1", "10", "10"]]
        base = extrair_conteudo_envio(_os(itens), itens_selecionados={"item-0"})
        com_inexistente = extrair_conteudo_envio(
            _os(itens), itens_selecionados={"item-0", "item-7"}
        )
        self.assertEqual(base["itens_conteudo"], com_inexistente["itens_conteudo"])
        self.assertEqual(base["selecionados"], com_inexistente["selecionados"])


if __name__ == "__main__":
    unittest.main()