# -*- coding: utf-8 -*-
"""Testes do conteúdo físico da remessa (Etapa 5D.7C).

Funções puras; não acessam banco, provedores ou emissor fiscal.
"""

import os
import sys
import unittest
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.conteudo import preparar_conteudo_fisico
from core.logistica.documento import SITUACAO_INSUFICIENTE, classificar_documento

_SIG = "a" * 64


def _os(equipamentos, os_id=1, itens=None):
    return {
        "os": {"id": os_id, "valor_total": 999.0, "sinal": 10.0, "saldo": 20.0},
        "itens": itens or [],
        "equipamentos": equipamentos,
    }


def _eq(ref="equip-0", descricao="Equipamento", defeito="Defeito",
        itens=None, assinatura=_SIG):
    return {
        "ref": ref,
        "descricao": descricao,
        "defeito": defeito,
        "itens": itens or [],
        "assinatura": assinatura,
    }


def _sel(ref="equip-0", assinatura=_SIG, selecionado=True, quantidade=1, itens=None):
    return {
        "ref": ref,
        "assinatura": assinatura,
        "selecionado": selecionado,
        "quantidade": quantidade,
        "itens": itens or [],
    }


def _item(ref="equip-0:item-0", mercadoria=True, condicao="SOLTO", quantidade=1):
    return {
        "ref": ref,
        "mercadoria_fisica": mercadoria,
        "condicao": condicao,
        "quantidade": quantidade,
    }


class TestConteudoFisico(unittest.TestCase):
    def test_nenhum_equipamento_por_padrao(self):
        r = preparar_conteudo_fisico(_os([_eq()]), {})
        self.assertEqual(r["equipamentos_transportados"], [])
        self.assertEqual(r["itens_soltos"], [])
        self.assertEqual(r["quantidade_mercadorias"], 0)

    def test_equipamento_selecionado_assinatura_valida(self):
        r = preparar_conteudo_fisico(_os([_eq()]), {"equipamentos": [_sel()]})
        self.assertEqual(len(r["equipamentos_transportados"]), 1)
        eq = r["equipamentos_transportados"][0]
        self.assertEqual(eq["ref"], "equip-0")
        self.assertEqual(eq["assinatura"], _SIG)
        self.assertEqual(eq["quantidade"], 1)
        self.assertEqual(r["quantidade_mercadorias"], 1)

    def test_equipamento_nao_selecionado_excluido(self):
        r = preparar_conteudo_fisico(
            _os([_eq()]), {"equipamentos": [_sel(selecionado=False)]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])

    def test_assinatura_divergente_invalida_tudo(self):
        selecao = {"equipamentos": [_sel(assinatura="b" * 64, itens=[_item()])]}
        r = preparar_conteudo_fisico(_os([_eq()]), selecao)
        self.assertEqual(r["equipamentos_transportados"], [])
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(any("assinatura divergente" in p for p in r["pendencias"]))

    def test_referencia_inexistente(self):
        r = preparar_conteudo_fisico(
            _os([_eq()]), {"equipamentos": [_sel(ref="equip-9")]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])
        self.assertTrue(any("inexistente" in p for p in r["pendencias"]))

    def test_item_nao_classificado_excluido(self):
        item = {"ref": "equip-0:item-0"}
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[item])]},
        )
        self.assertEqual(r["itens_soltos"], [])
        self.assertEqual(r["pendencias"], [])

    def test_item_solto_incluido(self):
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["Peça X", "1", "10", "10", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[_item()])]},
        )
        self.assertEqual(len(r["itens_soltos"]), 1)
        item = r["itens_soltos"][0]
        self.assertEqual(item["ref"], "equip-0:item-0")
        self.assertEqual(item["equip_origem"], "equip-0")
        self.assertEqual(item["descricao"], "Peça X")
        self.assertEqual(item["condicao"], "SOLTO")
        self.assertEqual(r["quantidade_mercadorias"], 2)

    def test_item_instalado_excluido(self):
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[_item(condicao="INSTALADO")])]},
        )
        self.assertEqual(r["itens_soltos"], [])

    def test_item_nao_mercadoria_excluido(self):
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[_item(mercadoria=False)])]},
        )
        self.assertEqual(r["itens_soltos"], [])

    def test_condicao_ausente_ou_desconhecida(self):
        for condicao in (None, "TRANSPORTADO"):
            item = _item()
            if condicao is None:
                item.pop("condicao")
            else:
                item["condicao"] = condicao
            r = preparar_conteudo_fisico(
                _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
                {"equipamentos": [_sel(itens=[item])]},
            )
            self.assertEqual(r["itens_soltos"], [])
            self.assertTrue(r["pendencias"])

    def test_item_sem_equipamento_valido(self):
        selecao = {"equipamentos": [_sel(selecionado=False, itens=[_item()])]}
        r = preparar_conteudo_fisico(_os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]), selecao)
        self.assertEqual(r["itens_soltos"], [])

    def test_item_duplicado(self):
        item = _item()
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[item, dict(item)])]},
        )
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(any("duplicada" in p for p in r["pendencias"]))

    def test_quantidade_mercadoria_independe_de_volumes(self):
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(quantidade=3, itens=[_item(quantidade=2)])]},
        )
        self.assertEqual(r["quantidade_mercadorias"], 5)
        self.assertNotIn("volumes", r)

    def test_quantidades_invalidas(self):
        for quantidade in (True, 1.0, 0, -1, "2"):
            r = preparar_conteudo_fisico(
                _os([_eq()]), {"equipamentos": [_sel(quantidade=quantidade)]}
            )
            self.assertEqual(r["equipamentos_transportados"], [], repr(quantidade))
            self.assertTrue(r["pendencias"])

    def test_valores_comerciais_nao_preenchem(self):
        selecao = _sel()
        selecao["valor_comercial"] = 100.0
        r = preparar_conteudo_fisico(_os([_eq()]), {"equipamentos": [selecao]})
        eq = r["equipamentos_transportados"][0]
        self.assertEqual(eq["valor_comercial"], 100.0)
        self.assertIsNone(eq["valor_declarado"])
        self.assertIsNone(eq["valor_segurado"])
        self.assertEqual(r["valores"], {"declarado": None, "segurado": None})

    def test_valores_da_os_ignorados(self):
        r = preparar_conteudo_fisico(_os([_eq()]), {"equipamentos": [_sel()]})
        eq = r["equipamentos_transportados"][0]
        self.assertIsNone(eq["valor_declarado"])
        self.assertIsNone(eq["valor_segurado"])
        self.assertIsNone(eq["valor_comercial"])

    def test_valores_invalidos(self):
        for valor in (True, float("nan"), float("inf"), "10", -1):
            selecao = _sel()
            selecao["valor_declarado"] = valor
            r = preparar_conteudo_fisico(_os([_eq()]), {"equipamentos": [selecao]})
            eq = r["equipamentos_transportados"][0]
            self.assertIsNone(eq["valor_declarado"], repr(valor))
            self.assertTrue(r["pendencias"])

    def test_legada_com_equipamento_implicito(self):
        os_resultado = _os([_eq(descricao="Antigo", defeito="D")], os_id=7)
        r = preparar_conteudo_fisico(os_resultado, {"equipamentos": [_sel()]})
        self.assertEqual(r["os_id"], 7)
        self.assertEqual(r["equipamentos_transportados"][0]["descricao"], "Antigo")

    def test_itens_gerais_nao_duplicados(self):
        gerais = [["G", "1", "1", "1", "ATIVO"]]
        os_resultado = _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])], itens=gerais)
        r = preparar_conteudo_fisico(
            os_resultado, {"equipamentos": [_sel(itens=[_item()])]}
        )
        self.assertEqual(len(r["itens_soltos"]), 1)
        self.assertEqual(r["itens_soltos"][0]["descricao"], "P")

    def test_nenhuma_gravacao_no_banco(self):
        with patch("config.get_db_connection") as mock_db:
            preparar_conteudo_fisico(_os([_eq()]), {"equipamentos": [_sel()]})
            mock_db.assert_not_called()

    def test_selecao_fisica_nao_altera_documento(self):
        conteudo = preparar_conteudo_fisico(_os([_eq()]), {"equipamentos": [_sel()]})
        r = classificar_documento({}, conteudo)
        self.assertEqual(r["situacao"], SITUACAO_INSUFICIENTE)
        self.assertFalse(r["documento_gerado"])
        self.assertIsNone(r["valor_declarado"])

    # -- Validação estrita de referências (Etapa 5D.7C.1) ------------------

    def _com_item(self, ref, itens=None):
        itens = itens if itens is not None else [["Peça X", "1", "10", "10", "ATIVO"]]
        selecao = {"equipamentos": [_sel(itens=[_item(ref=ref)])]}
        return preparar_conteudo_fisico(_os([_eq(itens=itens)]), selecao)

    def test_ref_valida_indice_existente(self):
        r = self._com_item("equip-0:item-0")
        self.assertEqual(len(r["itens_soltos"]), 1)
        self.assertEqual(r["itens_soltos"][0]["ref"], "equip-0:item-0")

    def test_ref_indice_inexistente(self):
        r = self._com_item("equip-0:item-999")
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(any("inválida" in p for p in r["pendencias"]))

    def test_ref_indice_negativo(self):
        r = self._com_item("equip-0:item--1")
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(r["pendencias"])

    def test_ref_sufixo_malformado(self):
        for ref in ("equip-0:outro-0", "equip-0:item-0-extra", "equip-0:item-"):
            r = self._com_item(ref)
            self.assertEqual(r["itens_soltos"], [], repr(ref))
            self.assertTrue(r["pendencias"])

    def test_ref_de_outro_equipamento(self):
        r = self._com_item("equip-1:item-0")
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(r["pendencias"])

    def test_ref_inventada_aponta_para_posicao_existente(self):
        r = self._com_item("equip-0:item-00")
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(r["pendencias"])

    def test_lista_de_itens_vazia(self):
        r = self._com_item("equip-0:item-0", itens=[])
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(r["pendencias"])

    def test_item_duplicado_ref_valida(self):
        item = _item(ref="equip-0:item-0")
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[item, dict(item)])]},
        )
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(any("duplicada" in p for p in r["pendencias"]))

    def test_nenhuma_ref_invalida_gera_mercadoria(self):
        refs = (
            "equip-0:item-999",
            "equip-0:item--1",
            "equip-0:outro-0",
            "equip-0:item-0-extra",
            "equip-0:item-00",
            "equip-1:item-0",
        )
        for ref in refs:
            r = self._com_item(ref)
            self.assertEqual(r["itens_soltos"], [], repr(ref))
            self.assertEqual(r["quantidade_mercadorias"], 1, repr(ref))

    # -- Robustez de assinaturas e duplicidades (Etapa 5D.7C.2) -----------

    def test_assinatura_atual_ausente(self):
        r = preparar_conteudo_fisico(
            _os([_eq(assinatura=None)]), {"equipamentos": [_sel()]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])
        self.assertTrue(any("atual ausente ou inválida" in p for p in r["pendencias"]))

    def test_assinatura_selecao_ausente(self):
        r = preparar_conteudo_fisico(
            _os([_eq()]), {"equipamentos": [_sel(assinatura=None)]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])
        self.assertTrue(any("seleção ausente ou inválida" in p for p in r["pendencias"]))

    def test_assinatura_menos_de_64(self):
        r = preparar_conteudo_fisico(
            _os([_eq()]), {"equipamentos": [_sel(assinatura="a" * 63)]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])

    def test_assinatura_mais_de_64(self):
        r = preparar_conteudo_fisico(
            _os([_eq()]), {"equipamentos": [_sel(assinatura="a" * 65)]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])

    def test_assinatura_caractere_nao_hex(self):
        r = preparar_conteudo_fisico(
            _os([_eq()]), {"equipamentos": [_sel(assinatura="g" * 64)]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])

    def test_duas_assinaturas_ausentes_nunca_autorizam(self):
        r = preparar_conteudo_fisico(
            _os([_eq(assinatura=None)]), {"equipamentos": [_sel(assinatura=None)]}
        )
        self.assertEqual(r["equipamentos_transportados"], [])
        self.assertEqual(r["itens_soltos"], [])

    def test_indice_com_milhares_de_digitos(self):
        ref = "equip-0:item-" + "9" * 5000
        r = self._com_item(ref)
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(r["pendencias"])

    def test_indice_excessivamente_longo_sem_mercadoria(self):
        ref = "equip-0:item-" + "1" * 5000
        r = self._com_item(ref)
        self.assertEqual(r["itens_soltos"], [])
        self.assertEqual(r["quantidade_mercadorias"], 1)

    def test_duplicada_primeira_nao_classificada_segunda_solto(self):
        item_nao = {"ref": "equip-0:item-0"}
        item_solto = _item(ref="equip-0:item-0")
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[item_nao, item_solto])]},
        )
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(any("duplicada" in p for p in r["pendencias"]))

    def test_duplicada_classificacoes_conflitantes(self):
        item_solto = _item(ref="equip-0:item-0", condicao="SOLTO")
        item_instalado = _item(ref="equip-0:item-0", condicao="INSTALADO")
        r = preparar_conteudo_fisico(
            _os([_eq(itens=[["P", "1", "1", "1", "ATIVO"]])]),
            {"equipamentos": [_sel(itens=[item_solto, item_instalado])]},
        )
        self.assertEqual(r["itens_soltos"], [])
        self.assertTrue(any("duplicada" in p for p in r["pendencias"]))

    def test_referencia_unica_solto_incluida(self):
        r = self._com_item("equip-0:item-0")
        self.assertEqual(len(r["itens_soltos"]), 1)


if __name__ == "__main__":
    unittest.main()