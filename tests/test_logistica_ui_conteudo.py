# -*- coding: utf-8 -*-
"""Testes da view-model pura do conteúdo físico (Etapa 5D.8.1)."""

import os
import sys
import unittest
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.conteudo import preparar_conteudo_fisico
from core.logistica.ui import FrmLogistica, montar_dados_conteudo


def _conteudo(**campos):
    base = {
        "os_id": 10,
        "equipamentos_transportados": [],
        "itens_soltos": [],
        "quantidade_mercadorias": 0,
        "valores": {"declarado": None, "segurado": None},
        "pendencias": [],
    }
    base.update(campos)
    return base


def _equipamento(**campos):
    base = {
        "ref": "equip-0",
        "assinatura": "a" * 64,
        "descricao": "Motor",
        "defeito": "Falha",
        "quantidade": 1,
        "valor_comercial": 100.0,
        "valor_declarado": None,
        "valor_segurado": None,
    }
    base.update(campos)
    return base


def _solto(**campos):
    base = {
        "ref": "equip-0:item-0",
        "equip_origem": "equip-0",
        "descricao": "Carretilha",
        "quantidade": 2,
        "valor_comercial": 50.0,
        "valor_declarado": None,
        "valor_segurado": None,
        "condicao": "SOLTO",
    }
    base.update(campos)
    return base


class TestMontarDadosConteudo(unittest.TestCase):
    def test_entrada_none(self):
        dados = montar_dados_conteudo(None)
        self.assertIsNone(dados["os_id"])
        self.assertEqual(dados["equipamentos_transportados"], [])
        self.assertEqual(dados["itens_soltos"], [])
        self.assertEqual(dados["volumes"], [])
        self.assertEqual(dados["quantidade_mercadorias"], 0)
        self.assertEqual(dados["quantidade_volumes"], 0)
        self.assertEqual(dados["valores"], {})
        self.assertEqual(dados["pendencias"], [])

    def test_estruturas_invalidas(self):
        for invalida in ("texto", 123, [], object()):
            dados = montar_dados_conteudo(invalida)
            self.assertEqual(dados["equipamentos_transportados"], [], msg=repr(invalida))
            self.assertEqual(dados["itens_soltos"], [], msg=repr(invalida))

    def test_entrada_incompleta(self):
        dados = montar_dados_conteudo({})
        self.assertIsNone(dados["os_id"])
        self.assertEqual(dados["quantidade_mercadorias"], 0)
        self.assertEqual(dados["quantidade_volumes"], 0)
        self.assertEqual(dados["pendencias"], [])

    def test_equipamentos_transportados(self):
        dados = montar_dados_conteudo(
            _conteudo(equipamentos_transportados=[_equipamento()])
        )
        self.assertEqual(len(dados["equipamentos_transportados"]), 1)
        equip = dados["equipamentos_transportados"][0]
        self.assertEqual(equip["ref"], "equip-0")
        self.assertEqual(equip["descricao"], "Motor")
        self.assertEqual(equip["defeito"], "Falha")
        self.assertEqual(equip["quantidade"], 1)
        self.assertEqual(equip["valor_comercial"], 100.0)
        self.assertIsNone(equip["valor_declarado"])
        self.assertNotIn("assinatura", equip)

    def test_itens_soltos_preservam_referencias(self):
        dados = montar_dados_conteudo(
            _conteudo(itens_soltos=[_solto()], quantidade_mercadorias=3)
        )
        self.assertEqual(len(dados["itens_soltos"]), 1)
        item = dados["itens_soltos"][0]
        self.assertEqual(item["ref"], "equip-0:item-0")
        self.assertEqual(item["equip_origem"], "equip-0")
        self.assertEqual(item["descricao"], "Carretilha")
        self.assertEqual(item["quantidade"], 2)
        self.assertEqual(item["condicao"], "SOLTO")

    def test_volumes_e_dimensoes(self):
        dados = montar_dados_conteudo(
            _conteudo(
                volumes=[
                    {
                        "peso_kg": 1.5,
                        "altura_cm": 10,
                        "largura_cm": 20,
                        "comprimento_cm": 30,
                        "tipo_embalagem": "Caixa",
                    },
                    {
                        "peso_kg": 2,
                        "altura_cm": 5,
                        "largura_cm": 6,
                        "comprimento_cm": 7,
                    },
                ]
            )
        )
        self.assertEqual(dados["quantidade_volumes"], 2)
        volume = dados["volumes"][0]
        self.assertEqual(volume["indice"], 0)
        self.assertEqual(volume["peso_kg"], 1.5)
        self.assertEqual(volume["altura_cm"], 10)
        self.assertEqual(volume["largura_cm"], 20)
        self.assertEqual(volume["comprimento_cm"], 30)
        self.assertEqual(volume["tipo_embalagem"], "Caixa")
        self.assertEqual(dados["volumes"][1]["tipo_embalagem"], "")

    def test_quantidade_mercadorias_diferente_de_volumes(self):
        dados = montar_dados_conteudo(
            _conteudo(
                quantidade_mercadorias=7,
                volumes=[{"peso_kg": 1}, {"peso_kg": 2}, {"peso_kg": 3}],
            )
        )
        self.assertEqual(dados["quantidade_mercadorias"], 7)
        self.assertEqual(dados["quantidade_volumes"], 3)
        self.assertEqual(len(dados["volumes"]), 3)

    def test_pendencias_preservadas(self):
        dados = montar_dados_conteudo(
            _conteudo(pendencias=["Referência inexistente.", "Quantidade inválida."])
        )
        self.assertEqual(
            dados["pendencias"],
            ["Referência inexistente.", "Quantidade inválida."],
        )

    def test_listas_vazias(self):
        dados = montar_dados_conteudo(_conteudo())
        self.assertEqual(dados["equipamentos_transportados"], [])
        self.assertEqual(dados["itens_soltos"], [])
        self.assertEqual(dados["volumes"], [])
        self.assertEqual(dados["pendencias"], [])

    def test_valores_nao_recalculados(self):
        dados = montar_dados_conteudo(
            _conteudo(
                equipamentos_transportados=[
                    _equipamento(valor_declarado=10.5, valor_segurado=20.25)
                ],
                itens_soltos=[_solto(valor_declarado=5.75)],
                valores={"declarado": 10.5, "segurado": 20.25},
            )
        )
        self.assertEqual(
            dados["equipamentos_transportados"][0]["valor_declarado"], 10.5
        )
        self.assertEqual(
            dados["equipamentos_transportados"][0]["valor_segurado"], 20.25
        )
        self.assertEqual(dados["itens_soltos"][0]["valor_declarado"], 5.75)
        self.assertEqual(dados["valores"], {"declarado": 10.5, "segurado": 20.25})

    def test_itens_invalidos_sao_ignorados(self):
        dados = montar_dados_conteudo(
            _conteudo(
                equipamentos_transportados=[None, "x", _equipamento()],
                itens_soltos=[None, 1, _solto()],
                volumes=[None, "x", {"peso_kg": 1}],
            )
        )
        self.assertEqual(len(dados["equipamentos_transportados"]), 1)
        self.assertEqual(len(dados["itens_soltos"]), 1)
        self.assertEqual(dados["quantidade_volumes"], 1)

    def test_objeto_com_to_dict(self):
        class _Conteudo:
            def to_dict(self):
                return _conteudo(equipamentos_transportados=[_equipamento()])

        dados = montar_dados_conteudo(_Conteudo())
        self.assertEqual(len(dados["equipamentos_transportados"]), 1)
        self.assertEqual(dados["equipamentos_transportados"][0]["ref"], "equip-0")


class TestEstadoTemporarioLogistica(unittest.TestCase):
    def _instancia(self):
        inst = object.__new__(FrmLogistica)
        inst._inicializar_estado_logistica()
        inst.ent_os = Mock()
        inst.ent_os.get.return_value = "10"
        inst._definir_mensagem = Mock()
        inst._limpar_resultados = Mock()
        inst._renderizar = Mock()
        inst._integrar_cliente = Mock()
        return inst

    def test_inicializacao_do_estado(self):
        with patch("core.logistica.ui.ctk.CTkToplevel.__init__", return_value=None), \
                patch.object(FrmLogistica, "title"), \
                patch.object(FrmLogistica, "geometry"), \
                patch.object(FrmLogistica, "configure"), \
                patch.object(FrmLogistica, "_construir_interface"), \
                patch.object(FrmLogistica, "protocol"):
            inst = FrmLogistica(None)
        self.assertIsNone(inst._os_resultado)
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})

    def test_estrutura_vazia_esperada_por_preparar_conteudo_fisico(self):
        inst = self._instancia()
        self.assertEqual(set(inst._selecao_conteudo), {"equipamentos"})
        self.assertEqual(inst._selecao_conteudo["equipamentos"], [])

    def test_consulta_bem_sucedida_armazena_resultado_integral(self):
        inst = self._instancia()
        resultado = {
            "os": {"id": 10, "cliente": "Ana"},
            "cliente_endereco": "",
            "itens": [["Motor", "1", "10", "10", "ATIVO"]],
            "equipamentos": [
                {"ref": "equip-0", "assinatura": "a" * 64, "descricao": "Motor"}
            ],
            "envios": [],
        }
        with patch(
            "core.logistica.ui.obter_os_para_logistica", return_value=resultado
        ):
            FrmLogistica.consultar_os(inst)
        self.assertIs(inst._os_resultado, resultado)
        self.assertEqual(inst._os_resultado["equipamentos"][0]["ref"], "equip-0")
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})
        inst._renderizar.assert_called_once()
        inst._integrar_cliente.assert_called_once_with(resultado)

    def test_reset_ao_iniciar_nova_consulta(self):
        inst = self._instancia()
        inst._os_resultado = {"equipamentos": [{"ref": "equip-9"}]}
        inst._selecao_conteudo = {
            "equipamentos": [{"ref": "equip-9", "selecionado": True}]
        }
        inst.ent_os.get.return_value = ""
        FrmLogistica.consultar_os(inst)
        self.assertIsNone(inst._os_resultado)
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})

    def test_consulta_inexistente_mantem_estado_limpo(self):
        inst = self._instancia()
        inst._os_resultado = {"equipamentos": [{"ref": "equip-9"}]}
        with patch(
            "core.logistica.ui.obter_os_para_logistica", return_value={"os": None}
        ):
            FrmLogistica.consultar_os(inst)
        self.assertIsNone(inst._os_resultado)
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})
        inst._renderizar.assert_not_called()

    def test_entrada_invalida_mantem_estado_limpo(self):
        inst = self._instancia()
        inst._os_resultado = {"equipamentos": [{"ref": "equip-9"}]}
        inst._selecao_conteudo = {
            "equipamentos": [{"ref": "equip-9", "selecionado": True}]
        }
        inst.ent_os.get.return_value = "   "
        FrmLogistica.consultar_os(inst)
        self.assertIsNone(inst._os_resultado)
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})

    def test_erro_durante_consulta_mantem_estado_limpo(self):
        inst = self._instancia()
        inst._os_resultado = {"equipamentos": [{"ref": "equip-9"}]}
        with patch(
            "core.logistica.ui.obter_os_para_logistica",
            side_effect=RuntimeError("falha"),
        ):
            FrmLogistica.consultar_os(inst)
        self.assertIsNone(inst._os_resultado)
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})
        inst._renderizar.assert_not_called()

    def test_nenhuma_referencia_antiga_permanece(self):
        inst = self._instancia()
        inst._os_resultado = {"equipamentos": [{"ref": "equip-9"}]}
        inst._selecao_conteudo = {
            "equipamentos": [{"ref": "equip-9", "selecionado": True}]
        }
        inst.ent_os.get.return_value = ""
        FrmLogistica.consultar_os(inst)
        self.assertNotIn("equip-9", str(inst._os_resultado))
        self.assertNotIn("equip-9", str(inst._selecao_conteudo))


class TestSelecaoEquipamentosItens(unittest.TestCase):
    def _os(self):
        return {
            "os": {"id": 10, "cliente": "Ana"},
            "cliente_endereco": "",
            "itens": [
                ["Carretilha", "2", "10", "20", "ATIVO"],
                ["Servico", "1", "5", "5", "AGUARDANDO"],
            ],
            "equipamentos": [
                {
                    "ref": "equip-0",
                    "descricao": "Motor",
                    "defeito": "Falha",
                    "itens": [
                        ["Carretilha", "2", "10", "20", "ATIVO"],
                        ["Servico", "1", "5", "5", "AGUARDANDO"],
                    ],
                    "assinatura": "a" * 64,
                }
            ],
            "envios": [],
        }

    def _instancia(self):
        inst = object.__new__(FrmLogistica)
        inst._os_resultado = self._os()
        inst._selecao_conteudo = {"equipamentos": []}
        return inst

    def test_selecionar_e_desmarcar_equipamento(self):
        inst = self._instancia()
        self.assertTrue(inst._alternar_equipamento("equip-0", True))
        selecao = inst._selecao_conteudo["equipamentos"][0]
        self.assertTrue(selecao["selecionado"])
        self.assertEqual(selecao["assinatura"], "a" * 64)
        self.assertTrue(inst._alternar_equipamento("equip-0", False))
        self.assertFalse(selecao["selecionado"])

    def test_referencia_inexistente_nao_seleciona(self):
        inst = self._instancia()
        self.assertFalse(inst._alternar_equipamento("equip-9", True))
        self.assertEqual(inst._selecao_conteudo["equipamentos"], [])

    def test_classificar_solto(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        self.assertTrue(
            inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        )
        resultado = inst._resultado_conteudo()
        self.assertEqual(len(resultado["equipamentos_transportados"]), 1)
        self.assertEqual(len(resultado["itens_soltos"]), 1)
        self.assertEqual(resultado["itens_soltos"][0]["ref"], "equip-0:item-0")
        self.assertEqual(resultado["quantidade_mercadorias"], 3)

    def test_classificar_instalado_nao_conta_como_solto(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "INSTALADO")
        resultado = inst._resultado_conteudo()
        self.assertEqual(len(resultado["equipamentos_transportados"]), 1)
        self.assertEqual(resultado["itens_soltos"], [])
        self.assertEqual(resultado["quantidade_mercadorias"], 1)

    def test_item_nao_classificado_nao_entra(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        resultado = inst._resultado_conteudo()
        self.assertEqual(resultado["itens_soltos"], [])
        self.assertEqual(resultado["quantidade_mercadorias"], 1)

    def test_equipamento_nao_selecionado_nao_entra(self):
        inst = self._instancia()
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        resultado = inst._resultado_conteudo()
        self.assertEqual(resultado["equipamentos_transportados"], [])
        self.assertEqual(resultado["itens_soltos"], [])

    def test_alterar_classificacao(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        self.assertEqual(len(inst._resultado_conteudo()["itens_soltos"]), 1)
        inst._classificar_item("equip-0", "equip-0:item-0", "INSTALADO")
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])

    def test_remover_classificacao(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        inst._classificar_item("equip-0", "equip-0:item-0", "NAO_INCLUIDO")
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])

    def test_preserva_refs_assinaturas_quantidades_e_valores(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        selecao = inst._selecao_conteudo["equipamentos"][0]
        item = selecao["itens"][0]
        self.assertEqual(selecao["ref"], "equip-0")
        self.assertEqual(selecao["assinatura"], "a" * 64)
        self.assertEqual(item["ref"], "equip-0:item-0")
        self.assertEqual(item["quantidade"], 2)
        self.assertIsNone(item["valor_comercial"])
        resultado = inst._resultado_conteudo()
        self.assertEqual(resultado["itens_soltos"][0]["quantidade"], 2)
        self.assertIsNone(resultado["itens_soltos"][0]["valor_declarado"])

    def test_reset_ao_consultar_outra_os(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        inst._limpar_estado_logistica()
        self.assertIsNone(inst._os_resultado)
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})
        self.assertNotIn("equip-0", str(inst._selecao_conteudo))

    def test_resultado_atualiza_a_cada_alteracao(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        self.assertEqual(
            len(inst._resultado_conteudo()["equipamentos_transportados"]), 1
        )
        inst._alternar_equipamento("equip-0", False)
        self.assertEqual(
            len(inst._resultado_conteudo()["equipamentos_transportados"]), 0
        )

    def test_condicao_invalida_nao_classifica(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-0:item-0", "INVENTADO")
        )
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])

    def test_item_invalido_nao_classifica(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-0:item-9", "SOLTO")
        )
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])


class TestCorrecoesSelecaoEquipamentosItens(unittest.TestCase):
    def _os(self, itens):
        return {
            "os": {"id": 10, "cliente": "Ana"},
            "cliente_endereco": "",
            "itens": itens,
            "equipamentos": [
                {
                    "ref": "equip-0",
                    "descricao": "Motor",
                    "defeito": "Falha",
                    "itens": itens,
                    "assinatura": "a" * 64,
                }
            ],
            "envios": [],
        }

    def _instancia(self, itens=None):
        inst = object.__new__(FrmLogistica)
        inst._os_resultado = self._os(
            itens if itens is not None else [["Carretilha", "2", "10", "20", "ATIVO"]]
        )
        inst._selecao_conteudo = {"equipamentos": []}
        inst._pendencias_selecao = []
        inst._atualizar_resultado_selecao = Mock()
        return inst

    def test_resumo_atualiza_ao_selecionar_e_desmarcar(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._alternar_equipamento("equip-0", False)
        self.assertEqual(inst._atualizar_resultado_selecao.call_count, 2)

    def test_resumo_atualiza_ao_classificar_e_alterar(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        inst._classificar_item("equip-0", "equip-0:item-0", "INSTALADO")
        self.assertEqual(inst._atualizar_resultado_selecao.call_count, 3)

    def test_quantidade_original_ausente(self):
        inst = self._instancia([["Carretilha"]])
        inst._alternar_equipamento("equip-0", True)
        resultado = inst._classificar_item(
            "equip-0", "equip-0:item-0", "SOLTO"
        )
        self.assertFalse(resultado)
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])
        self.assertTrue(
            any("quantidade original" in p for p in inst._pendencias_selecao)
        )

    def test_quantidade_original_invalida(self):
        for invalida in (["X", "abc"], ["X", "0"], ["X", "-1"], ["X", True]):
            inst = self._instancia(invalida)
            inst._alternar_equipamento("equip-0", True)
            self.assertFalse(
                inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO"),
                msg=repr(invalida),
            )
            self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])
            self.assertTrue(inst._pendencias_selecao)

    def test_quantidade_original_valida_preservada(self):
        inst = self._instancia([["Carretilha", "2", "10", "20", "ATIVO"]])
        inst._alternar_equipamento("equip-0", True)
        self.assertTrue(
            inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        )
        item = inst._selecao_conteudo["equipamentos"][0]["itens"][0]
        self.assertEqual(item["quantidade"], 2)
        self.assertEqual(
            inst._resultado_conteudo()["itens_soltos"][0]["quantidade"], 2
        )

    def test_referencia_nao_canonica(self):
        for ref in ("equip-0:item-00", "equip-0:item-01", "equip-0:item-1x"):
            inst = self._instancia(
                [["A", "1", "1", "1", "ATIVO"], ["B", "1", "1", "1", "ATIVO"]]
            )
            inst._alternar_equipamento("equip-0", True)
            self.assertFalse(
                inst._classificar_item("equip-0", ref, "SOLTO"), msg=ref
            )
            self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])

    def test_referencia_de_outro_equipamento(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-1:item-0", "SOLTO")
        )
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])

    def test_referencia_inexistente(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-0:item-9", "SOLTO")
        )
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])

    def test_compatibilidade_integral_com_preparar_conteudo_fisico(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        esperado = preparar_conteudo_fisico(
            inst._os_resultado, inst._selecao_conteudo
        )
        self.assertEqual(inst._resultado_conteudo(), esperado)


class TestValidacaoReferenciasEPendencias(unittest.TestCase):
    def _os(self, itens):
        return {
            "os": {"id": 10, "cliente": "Ana"},
            "cliente_endereco": "",
            "itens": itens,
            "equipamentos": [
                {
                    "ref": "equip-0",
                    "descricao": "Motor",
                    "defeito": "Falha",
                    "itens": itens,
                    "assinatura": "a" * 64,
                }
            ],
            "envios": [],
        }

    def _instancia(self, itens=None):
        inst = object.__new__(FrmLogistica)
        inst._os_resultado = self._os(
            itens if itens is not None else [["Carretilha", "2", "10", "20", "ATIVO"]]
        )
        inst._selecao_conteudo = {"equipamentos": []}
        inst._pendencias_selecao = []
        inst._atualizar_resultado_selecao = Mock()
        return inst

    def test_referencia_invalida_com_nao_incluido(self):
        inst = self._instancia()
        antes_selecao = {"equipamentos": []}
        inst._selecao_conteudo = antes_selecao
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-0:item-9", "NAO_INCLUIDO")
        )
        self.assertEqual(inst._selecao_conteudo, antes_selecao)
        self.assertEqual(inst._pendencias_selecao, [])

    def test_referencia_invalida_com_nao_classificado(self):
        inst = self._instancia()
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-0:item-00", "")
        )
        self.assertEqual(inst._selecao_conteudo, {"equipamentos": []})
        self.assertEqual(inst._pendencias_selecao, [])

    def test_referencia_valida_com_nao_incluido(self):
        inst = self._instancia()
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        self.assertTrue(
            inst._classificar_item("equip-0", "equip-0:item-0", "NAO_INCLUIDO")
        )
        self.assertEqual(
            inst._selecao_conteudo["equipamentos"][0]["itens"], []
        )

    def test_pendencia_removida_ao_desmarcar_equipamento(self):
        inst = self._instancia([["Carretilha"]])
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        self.assertTrue(inst._pendencias_selecao)
        inst._alternar_equipamento("equip-0", False)
        self.assertEqual(inst._pendencias_selecao, [])
        self.assertEqual(
            inst._selecao_conteudo["equipamentos"][0]["itens"][0]["condicao"],
            "SOLTO",
        )

    def test_pendencia_reidentificada_ao_selecionar_novamente(self):
        inst = self._instancia([["Carretilha"]])
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        inst._alternar_equipamento("equip-0", False)
        inst._alternar_equipamento("equip-0", True)
        self.assertEqual(len(inst._pendencias_selecao), 1)
        self.assertIn("quantidade original", inst._pendencias_selecao[0])

    def test_instalado_com_quantidade_ausente(self):
        inst = self._instancia([["Motor"]])
        inst._alternar_equipamento("equip-0", True)
        self.assertTrue(
            inst._classificar_item("equip-0", "equip-0:item-0", "INSTALADO")
        )
        self.assertEqual(inst._pendencias_selecao, [])
        resultado = inst._resultado_conteudo()
        self.assertEqual(resultado["itens_soltos"], [])
        self.assertEqual(len(resultado["equipamentos_transportados"]), 1)

    def test_instalado_com_quantidade_invalida(self):
        for invalida in (["X", "abc"], ["X", "0"], ["X", "-1"]):
            inst = self._instancia(invalida)
            inst._alternar_equipamento("equip-0", True)
            self.assertTrue(
                inst._classificar_item("equip-0", "equip-0:item-0", "INSTALADO"),
                msg=repr(invalida),
            )
            self.assertEqual(inst._pendencias_selecao, [])
            self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])

    def test_solto_com_quantidade_invalida_continua_bloqueado(self):
        inst = self._instancia([["X", "abc"]])
        inst._alternar_equipamento("equip-0", True)
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        )
        self.assertEqual(inst._resultado_conteudo()["itens_soltos"], [])
        self.assertTrue(inst._pendencias_selecao)

    def test_selecao_e_classificacoes_validas_preservadas(self):
        inst = self._instancia(
            [["Carretilha", "2", "10", "20", "ATIVO"], ["Servico", "1", "5", "5", "ATIVO"]]
        )
        inst._alternar_equipamento("equip-0", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        inst._classificar_item("equip-0", "equip-0:item-1", "INSTALADO")
        inst._classificar_item("equip-0", "equip-0:item-0", "NAO_INCLUIDO")
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        selecao = inst._selecao_conteudo["equipamentos"][0]
        self.assertTrue(selecao["selecionado"])
        self.assertEqual(selecao["assinatura"], "a" * 64)
        self.assertEqual(len(selecao["itens"]), 2)
        resultado = inst._resultado_conteudo()
        self.assertEqual(len(resultado["equipamentos_transportados"]), 1)
        self.assertEqual(len(resultado["itens_soltos"]), 1)
        self.assertEqual(resultado["itens_soltos"][0]["quantidade"], 2)


class TestPendenciasQuantidadePorSelecao(unittest.TestCase):
    def _os(self, com_segundo_equipamento=False):
        equipamentos = [
            {
                "ref": "equip-0",
                "descricao": "Motor",
                "defeito": "Falha",
                "itens": [["Carretilha"]],
                "assinatura": "a" * 64,
            }
        ]
        if com_segundo_equipamento:
            equipamentos.append(
                {
                    "ref": "equip-1",
                    "descricao": "Outro",
                    "defeito": "Defeito",
                    "itens": [["Carretilha"]],
                    "assinatura": "b" * 64,
                }
            )
        return {
            "os": {"id": 10, "cliente": "Ana"},
            "cliente_endereco": "",
            "itens": [["Carretilha"]],
            "equipamentos": equipamentos,
            "envios": [],
        }

    def _instancia(self, com_segundo_equipamento=False):
        inst = object.__new__(FrmLogistica)
        inst._os_resultado = self._os(com_segundo_equipamento)
        inst._selecao_conteudo = {"equipamentos": []}
        inst._pendencias_selecao = []
        inst._atualizar_resultado_selecao = Mock()
        return inst

    def test_solto_invalido_desmarcado_nao_gera_pendencia(self):
        inst = self._instancia()
        self.assertFalse(
            inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        )
        self.assertEqual(inst._pendencias_selecao, [])
        item = inst._selecao_conteudo["equipamentos"][0]["itens"][0]
        self.assertEqual(item["condicao"], "SOLTO")
        self.assertFalse(item["mercadoria_fisica"])

    def test_pendencia_aparece_ao_selecionar_e_desaparece_ao_desmarcar(self):
        inst = self._instancia()
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        self.assertEqual(inst._pendencias_selecao, [])
        inst._alternar_equipamento("equip-0", True)
        self.assertEqual(len(inst._pendencias_selecao), 1)
        self.assertIn("quantidade original", inst._pendencias_selecao[0])
        inst._alternar_equipamento("equip-0", False)
        self.assertEqual(inst._pendencias_selecao, [])

    def test_desmarcar_nao_remove_pendencia_de_outro_equipamento(self):
        inst = self._instancia(com_segundo_equipamento=True)
        inst._alternar_equipamento("equip-0", True)
        inst._alternar_equipamento("equip-1", True)
        inst._classificar_item("equip-0", "equip-0:item-0", "SOLTO")
        inst._classificar_item("equip-1", "equip-1:item-0", "SOLTO")
        self.assertEqual(len(inst._pendencias_selecao), 2)
        inst._alternar_equipamento("equip-0", False)
        self.assertEqual(len(inst._pendencias_selecao), 1)
        self.assertIn("equip-1:item-0", inst._pendencias_selecao[0])
        self.assertNotIn("equip-0:item-0", inst._pendencias_selecao[0])


if __name__ == "__main__":
    unittest.main()