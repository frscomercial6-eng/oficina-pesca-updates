# -*- coding: utf-8 -*-
"""Testes do núcleo de classificação documental (Etapa 5D.5.4.1).

Funções puras; não acessam banco, provedores ou emissor fiscal.
"""

import os
import sys
import unittest

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.documento import (
    SITUACAO_DECLARACAO,
    SITUACAO_INSUFICIENTE,
    SITUACAO_NF,
    classificar_documento,
)

_CHAVE = "1" * 44


def _conteudo(itens):
    return {"itens_conteudo": itens}


_ITEM = {"ref": "item-0", "nome": "Motor", "quantidade": 1, "valor_unitario": 100.0}


class TestClassificarDocumento(unittest.TestCase):
    def test_nf_chave_valida_correspondencia_integral(self):
        nf = {"chave": _CHAVE, "numero": "1", "autorizada": True, "itens": [
            {"nome": "Motor", "quantidade": 1, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_NF)
        self.assertTrue(r["correspondencia"]["integral"])
        self.assertIsNone(r["valor_declarado"])

    def test_nf_autorizada_ausente(self):
        nf = {"chave": _CHAVE, "itens": [{"nome": "Motor", "quantidade": 1, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertTrue(any("Autorização" in p for p in r["pendencias"]))

    def test_nf_autorizada_false(self):
        nf = {"chave": _CHAVE, "autorizada": False,
              "itens": [{"nome": "Motor", "quantidade": 1, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_nf_autorizada_true(self):
        nf = {"chave": _CHAVE, "autorizada": True,
              "itens": [{"nome": "Motor", "quantidade": 1, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_NF)

    def test_chave_invalida(self):
        nf = {"chave": "123", "itens": [{"nome": "Motor", "quantidade": 1, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_nf_sem_itens(self):
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info={"chave": _CHAVE, "itens": []})
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_item_divergente(self):
        nf = {"chave": _CHAVE, "itens": [{"nome": "Outro", "quantidade": 1, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertEqual(r["correspondencia"]["itens"][0]["status"], "divergente")

    def test_quantidade_divergente(self):
        nf = {"chave": _CHAVE, "itens": [{"nome": "Motor", "quantidade": 2, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_preco_divergente(self):
        nf = {"chave": _CHAVE, "itens": [{"nome": "Motor", "quantidade": 1, "valor_unitario": 90.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_descricao_ambigua(self):
        nf = {"chave": _CHAVE, "itens": [{"quantidade": 1, "valor_unitario": 100.0}]}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertEqual(r["correspondencia"]["itens"][0]["status"], "nao_comparavel")

    def test_declaracao_elegivel_nao_gerada(self):
        r = classificar_documento(
            {}, _conteudo([_ITEM]),
            declaracao_info={"elegivel": True, "dados_completos": True, "gerado": False},
        )
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertTrue(r["declaracao_preparada"])
        self.assertFalse(r["documento_gerado"])

    def test_declaracao_gerada(self):
        r = classificar_documento(
            {}, _conteudo([_ITEM]),
            declaracao_info={"elegivel": True, "dados_completos": True, "gerado": True},
        )
        self.assertEqual(r["situacao"], SITUACAO_DECLARACAO)
        self.assertTrue(r["documento_gerado"])

    def test_declaracao_sem_elegibilidade(self):
        r = classificar_documento(
            {}, _conteudo([_ITEM]),
            declaracao_info={"elegivel": False, "dados_completos": True, "gerado": True},
        )
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_dados_incompletos(self):
        r = classificar_documento({}, _conteudo([]), nf_info={"chave": _CHAVE, "itens": []})
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertTrue(any("Nenhum item" in p for p in r["pendencias"]))

    def test_documentacao_ausente(self):
        r = classificar_documento({}, _conteudo([_ITEM]))
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_valor_total_ignorado(self):
        os_resultado = {"os": {"valor_total": 999.0}}
        r = classificar_documento(os_resultado, _conteudo([_ITEM]))
        self.assertIsNone(r["valor_declarado"])

    def test_preserva_itens_selecionados(self):
        r = classificar_documento({}, _conteudo([_ITEM]))
        self.assertEqual(r["itens_conteudo"], [_ITEM])

    def test_nao_classifica_automaticamente(self):
        # Sem nf_info/declaracao_info, nunca presume NF ou declaração.
        r = classificar_documento({}, _conteudo([_ITEM]))
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertFalse(r["documento_gerado"])
        self.assertFalse(r["declaracao_preparada"])

    def test_chave_com_letras(self):
        nf = {"chave": _CHAVE + "A", "autorizada": True, "itens": []}
        r = classificar_documento({}, _conteudo([_ITEM]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertTrue(any("chave" in p for p in r["pendencias"]))

    def test_chave_com_espacos_ou_pontuacao(self):
        for chave in (" " + _CHAVE, _CHAVE[:43] + ".", _CHAVE[:20] + " " + _CHAVE[21:]):
            r = classificar_documento({}, _conteudo([_ITEM]),
                                      nf_info={"chave": chave, "autorizada": True, "itens": []})
            self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE, repr(chave))

    def test_chave_digitos_unicode_rejeitada(self):
        chave_unicode = "\u0660" * 44
        r = classificar_documento({}, _conteudo([_ITEM]),
                                  nf_info={"chave": chave_unicode, "autorizada": True, "itens": []})
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertTrue(any("chave" in p for p in r["pendencias"]))

    def test_item_conteudo_nao_dicionario(self):
        r = classificar_documento({}, _conteudo(["x"]),
                                  nf_info={"chave": _CHAVE, "autorizada": True,
                                           "itens": [{"nome": "Motor", "quantidade": 1, "valor_unitario": 100.0}]})
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_item_nf_nao_dicionario(self):
        r = classificar_documento({}, _conteudo([_ITEM]),
                                  nf_info={"chave": _CHAVE, "autorizada": True, "itens": ["x"]})
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertEqual(r["correspondencia"]["itens"][0]["status"], "nao_comparavel")

    def test_itens_em_ordem_diferente(self):
        item_a = {"ref": "item-0", "nome": "A", "quantidade": 1, "valor_unitario": 10.0}
        item_b = {"ref": "item-1", "nome": "B", "quantidade": 2, "valor_unitario": 20.0}
        nf = {"chave": _CHAVE, "autorizada": True, "itens": [
            {"nome": "B", "quantidade": 2, "valor_unitario": 20.0},
            {"nome": "A", "quantidade": 1, "valor_unitario": 10.0},
        ]}
        r = classificar_documento({}, _conteudo([item_a, item_b]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_NF)
        self.assertTrue(r["correspondencia"]["integral"])

    def test_itens_repetidos_ambiguidade(self):
        item = {"ref": "item-0", "nome": "A", "quantidade": 1, "valor_unitario": 10.0}
        nf = {"chave": _CHAVE, "autorizada": True, "itens": [
            {"nome": "A", "quantidade": 1, "valor_unitario": 10.0},
            {"nome": "A", "quantidade": 1, "valor_unitario": 10.0},
        ]}
        r = classificar_documento({}, _conteudo([item, dict(item, ref="item-1")]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)

    def test_item_nf_nao_reutilizado(self):
        item = {"ref": "item-0", "nome": "A", "quantidade": 1, "valor_unitario": 10.0}
        nf = {"chave": _CHAVE, "autorizada": True, "itens": [
            {"nome": "A", "quantidade": 1, "valor_unitario": 10.0},
        ]}
        r = classificar_documento({}, _conteudo([item, dict(item, ref="item-1")]), nf_info=nf)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)


if __name__ == "__main__":
    unittest.main()