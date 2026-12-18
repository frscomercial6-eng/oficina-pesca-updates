# -*- coding: utf-8 -*-
"""F1 Logística: janela independente conectada (menu, cotação/seleção,
contratação pela cotação escolhida, oficina_id real, volumes reais,
rastreio persistido e impressão sem re-contratar). Sem Tk e sem rede.
"""

import contextlib
import json
import os
import string
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import menu  # noqa: E402
from core.logistica import ui as ui_mod  # noqa: E402
from core.logistica.os_integration import OperacaoPendenteConciliacao  # noqa: E402
from core.logistica.ui import (  # noqa: E402
    FrmLogistica,
    envio_persistido_mais_recente,
    montar_volumes_reais,
    rota_cep_valido,
    rotulo_cotacao,
)

COT_SF = {
    "provider": "superfrete",
    "transportadora": "Correios",
    "servico": "PAC",
    "valor_cotado": 25.5,
    "prazo_dias": 5,
    "service_id": 11,
}
COT_ME = {
    "provider": "melhor_envio",
    "transportadora": "Jadlog",
    "servico": "Expresso",
    "valor_cotado": 40.0,
    "prazo_dias": 2,
    "service_id": 22,
}
# Segunda opção de frete do SuperFrete (serviço diferente), para testar
# renderização/seleção/contratação de múltiplas cotações sem oferecer
# Melhor Envio ao cliente (que é o único provedor apresentado).
COT_SF2 = {
    "provider": "superfrete",
    "transportadora": "Transportadora Teste",
    "servico": "Grútis",
    "valor_cotado": 30.0,
    "prazo_dias": 3,
    "service_id": 33,
}


def _entry(texto):
    entry = Mock()
    entry.get.return_value = texto
    return entry


def _instancia(envios=None):
    inst = object.__new__(FrmLogistica)
    inst.master = SimpleNamespace(role="ADMIN", _oficina_id="oficina-real-1")
    inst._os_resultado = {
        "os": {"id": 10, "valor_total": 100.0},
        "cliente_endereco": {
            "cep": "01310100",
            "nome": "Cliente",
            "rua": "Av. Paulista",
            "numero": "1000",
            "bairro": "Bela Vista",
            "cidade": "São Paulo",
            "estado": "SP",
        },
        "remetente": {
            "cep": "20040002",
            "nome": "Oficina",
            "rua": "Rua A",
            "numero": "1",
            "bairro": "Centro",
            "cidade": "Rio de Janeiro",
            "estado": "RJ",
        },
        "envios": list(envios or []),
    }
    inst._selecao_conteudo = {
        "equipamentos": [{"ref": "equip-0", "selecionado": True}]
    }
    inst._pendencias_selecao = []
    inst._cotacoes = []
    inst._cotacao_selecionada = None
    inst._volumes_cotacao = []
    inst._equipamento_ref_cotacao = None
    inst._ultimo_envio = None
    inst.ent_peso = _entry("1,5")
    inst.ent_altura = _entry("10")
    inst.ent_largura = _entry("20")
    inst.ent_comprimento = _entry("30")
    inst.ent_volumes = _entry("2")
    inst.ent_valor_cobrado = _entry("40,00")
    inst.ent_valor_cobrado.delete = Mock()
    inst.ent_valor_cobrado.insert = Mock()
    inst.lbl_mensagem = Mock()
    inst.area_resultados = Mock()
    inst.area_resultados.winfo_children.return_value = []
    for nome in (
        "btn_cotar",
        "btn_etiqueta",
        "btn_rastrear",
        "btn_visualizar",
        "btn_imprimir",
    ):
        setattr(inst, nome, Mock())
    return inst


def _mensagem(inst):
    chamadas = inst.lbl_mensagem.configure.call_args_list
    if not chamadas:
        return ""
    return str(chamadas[-1].kwargs.get("text", ""))


class TestPuros(unittest.TestCase):
    def test_volumes_reais_validos(self):
        vols = montar_volumes_reais("1,5", "10", "20.5", "30", "2")
        self.assertEqual(len(vols), 2)
        self.assertEqual(vols[0]["peso_kg"], 1.5)
        self.assertEqual(vols[0]["largura_cm"], 20.5)
        vols[0]["peso_kg"] = 9
        self.assertNotEqual(vols[1]["peso_kg"], 9)

    def test_volumes_invalidos_levantam(self):
        for args in [
            ("", "10", "20", "30", "1"),
            ("0", "10", "20", "30", "1"),
            ("1", "-5", "20", "30", "1"),
            ("1", "10", "20", "30", "0"),
            ("abc", "10", "20", "30", "1"),
        ]:
            with self.assertRaises(ValueError, msg=str(args)):
                montar_volumes_reais(*args)

    def test_cep_e_rotulo_e_envio(self):
        self.assertTrue(rota_cep_valido("01310-100"))
        self.assertFalse(rota_cep_valido("0131"))
        self.assertIn("SuperFrete", rotulo_cotacao(COT_SF))
        # Rótulo interno de Melhor Envio permanece preservado (não oferecido ao cliente)
        self.assertIn("Melhor Envio", rotulo_cotacao(COT_ME))
        self.assertNotEqual(rotulo_cotacao(COT_SF), rotulo_cotacao(COT_ME))
        envios = [
            {"id": 3, "provider_shipment_id": ""},
            {"id": 5, "provider_shipment_id": "SF1"},
            {"id": 9, "provider_shipment_id": "ME9"},
        ]
        self.assertEqual(envio_persistido_mais_recente(envios)["id"], 9)
        self.assertIsNone(envio_persistido_mais_recente([{"id": 1}]))


class TestAcoes(unittest.TestCase):
    def _cotar(self, inst):
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "cotar_fretes_os", return_value=[COT_SF, COT_SF2]) as mock_cotar:
            inst._renderizar_cotacoes = Mock()
            inst._acao_cotar_frete()
        return mock_cotar

    def test_cotacao_dois_provedores_volumes_e_oficina_reais(self):
        inst = _instancia()
        mock_cotar = self._cotar(inst)
        mock_cotar.assert_called_once()
        args = mock_cotar.call_args.args
        self.assertEqual(args[0], 10)  # os_id
        self.assertEqual(args[1], "ADMIN")
        self.assertEqual(args[2], "equip-0")
        dados = args[3]
        self.assertEqual(dados["oficina_id"], "oficina-real-1")
        self.assertNotEqual(dados["oficina_id"], "10")
        self.assertEqual(dados["origem_cep"], "20040002")
        self.assertEqual(dados["destino_cep"], "01310100")
        self.assertEqual(len(dados["volumes"]), 2)
        self.assertEqual(dados["volumes"][0]["peso_kg"], 1.5)
        self.assertEqual(len(inst._cotacoes), 2)
        # O cliente só vê cotações do SuperFrete
        self.assertEqual({c["provider"] for c in inst._cotacoes}, {"superfrete"})

    def test_cotacao_padrao_nao_oferece_melhor_envio(self):
        """A cotação real (sem provedores explícitos) não inclui Melhor Envio."""
        from core.logistica.frete import cotar_fretes
        from core.logistica.providers.base import obter_provedor

        def _fake(provider, oficina_id=None):
            if provider == "superfrete":
                return Mock(cotar=Mock(return_value=[COT_SF]))
            raise AssertionError("melhor_envio não deveria ser cotado no padrão")

        with patch("core.logistica.frete.obter_provedor", side_effect=_fake), \
            patch("core.logistica.frete.licenca_logistica_validada", return_value=contextlib.nullcontext()):
            cotacoes = cotar_fretes(
                {
                    "origem_cep": "20040002",
                    "destino_cep": "01310100",
                    "volumes": [{"peso_kg": 1.5, "altura_cm": 10, "largura_cm": 20, "comprimento_cm": 30}],
                }
            )
        self.assertEqual([c["provider"] for c in cotacoes], ["superfrete"])

    def test_cotacao_sem_pacote_nao_chama_provedor(self):
        inst = _instancia()
        inst.ent_peso = _entry("")
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "cotar_fretes_os") as mock_cotar:
            inst._acao_cotar_frete()
        mock_cotar.assert_not_called()
        self.assertIn("pacote", _mensagem(inst).lower())

    def test_cotacao_sem_cep_nao_chama_provedor(self):
        inst = _instancia()
        inst._os_resultado["remetente"] = {}
        inst._os_resultado["cliente_endereco"] = {}
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "cotar_fretes_os") as mock_cotar:
            inst._acao_cotar_frete()
        mock_cotar.assert_not_called()

    def test_selecao_preserva_cotacao_exata(self):
        inst = _instancia()
        self._cotar(inst)
        inst._ao_selecionar_cotacao(1)
        self.assertEqual(inst._cotacao_selecionada, COT_SF2)
        self.assertIsNot(inst._cotacao_selecionada, COT_SF2)

    def test_contratar_usa_cotacao_selecionada_e_nao_repete(self):
        inst = _instancia()
        self._cotar(inst)
        inst._ao_selecionar_cotacao(1)
        retorno = {
            "id": 7,
            "provider": "superfrete",
            "provider_shipment_id": "SF2",
            "tracking_url": "https://exemplo/etiqueta.pdf",
        }
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod.messagebox, "askyesno", return_value=True), \
            patch.object(ui_mod, "contratar_frete_os", return_value=retorno) as mock_contr:
            inst._acao_gerar_etiqueta()
            mock_contr.assert_called_once()
            args = mock_contr.call_args.args
            self.assertEqual(args[0], 10)
            self.assertEqual(args[3], COT_SF2)  # cotação efetivamente contratada
            self.assertEqual(args[4]["oficina_id"], "oficina-real-1")
            self.assertNotEqual(args[4]["oficina_id"], "10")
            self.assertEqual(len(args[4]["volumes"]), 2)
            self.assertEqual(args[4]["volumes"][0]["peso_kg"], 1.5)
            self.assertEqual(inst._ultimo_envio["provider_shipment_id"], "SF2")
            # Segunda tentativa sem nova seleção: NÃO contrata de novo.
            inst._acao_gerar_etiqueta()
            self.assertEqual(mock_contr.call_count, 1)

    def test_contratar_cancelado_na_confirmacao(self):
        inst = _instancia()
        self._cotar(inst)
        inst._ao_selecionar_cotacao(0)
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod.messagebox, "askyesno", return_value=False), \
            patch.object(ui_mod, "contratar_frete_os") as mock_contr:
            inst._acao_gerar_etiqueta()
        mock_contr.assert_not_called()

    def test_contratar_volumes_alterados_exige_recotar(self):
        inst = _instancia()
        self._cotar(inst)
        inst._ao_selecionar_cotacao(0)
        inst.ent_peso = _entry("9")
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod.messagebox, "askyesno", return_value=True), \
            patch.object(ui_mod, "contratar_frete_os") as mock_contr:
            inst._acao_gerar_etiqueta()
        mock_contr.assert_not_called()

    def test_contratar_pendente_nao_tenta_novamente(self):
        inst = _instancia()
        self._cotar(inst)
        inst._ao_selecionar_cotacao(0)
        exc = OperacaoPendenteConciliacao("incerto", "op-9")
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod.messagebox, "askyesno", return_value=True), \
            patch.object(ui_mod, "contratar_frete_os", side_effect=exc) as mock_contr:
            inst._acao_gerar_etiqueta()
        self.assertEqual(mock_contr.call_count, 1)
        self.assertIn("op-9", _mensagem(inst))

    def test_rastrear_envio_persistido_real(self):
        inst = _instancia(envios=[{
            "id": 7,
            "provider": "superfrete",
            "provider_shipment_id": "SF1",
            "status_envio": "CONTRATADO",
            "codigo_rastreio": "BR123",
        }])
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "consultar_rastreamento_os", return_value={
                "status": "EM_TRANSITO", "codigo_rastreio": "BR123", "eventos": [{}],
            }) as mock_rast:
            inst._acao_rastrear()
        mock_rast.assert_called_once_with(10, "ADMIN", 7)
        self.assertIn("BR123", _mensagem(inst))

    def test_rastrear_sem_envio_nao_chama_provedor(self):
        inst = _instancia()
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "consultar_rastreamento_os") as mock_rast:
            inst._acao_rastrear()
        mock_rast.assert_not_called()

    def test_visualizar_do_cache_sem_contratar(self):
        inst = _instancia(envios=[{
            "id": 7, "provider": "superfrete", "provider_shipment_id": "SF1",
        }])
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "caminho_etiqueta_local", return_value="/tmp/e.pdf"), \
            patch.object(ui_mod, "baixar_etiqueta") as mock_baixar, \
            patch.object(ui_mod, "visualizar_etiqueta") as mock_ver, \
            patch.object(ui_mod, "contratar_frete_os") as mock_contr:
            inst._acao_visualizar_etiqueta()
        mock_ver.assert_called_once_with("/tmp/e.pdf")
        mock_baixar.assert_not_called()
        mock_contr.assert_not_called()

    def test_imprimir_baixa_url_real_sem_contratar(self):
        inst = _instancia(envios=[{
            "id": 7,
            "provider": "superfrete",
            "provider_shipment_id": "SF1",
            "tracking_url": "https://exemplo/e.pdf",
        }])
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "caminho_etiqueta_local", return_value=None), \
            patch.object(ui_mod, "baixar_etiqueta", return_value={"caminho": "/tmp/e.pdf"}) as mock_baixar, \
            patch.object(ui_mod, "imprimir_etiqueta") as mock_imp, \
            patch.object(ui_mod, "contratar_frete_os") as mock_contr:
            inst._acao_imprimir_etiqueta()
        mock_baixar.assert_called_once()
        mock_imp.assert_called_once_with("/tmp/e.pdf")
        mock_contr.assert_not_called()

    def test_imprimir_indisponivel_registra_limitacao(self):
        inst = _instancia(envios=[{
            "id": 7, "provider": "superfrete", "provider_shipment_id": "SF1",
        }])
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "caminho_etiqueta_local", return_value=None), \
            patch.object(ui_mod, "baixar_etiqueta") as mock_baixar, \
            patch.object(ui_mod, "imprimir_etiqueta") as mock_imp:
            inst._acao_imprimir_etiqueta()
        mock_baixar.assert_not_called()
        mock_imp.assert_not_called()

    def test_limpar_estado_sem_botoes_nao_levanta(self):
        inst = object.__new__(FrmLogistica)
        inst._limpar_estado_logistica()  # fakes antigos sem btn_*: não deve falhar
        self.assertIsNone(inst._os_resultado)

    def test_oficina_id_nunca_e_id_da_os(self):
        inst = _instancia()
        inst.master = SimpleNamespace(role="ADMIN")
        with patch.dict(os.environ, {}, clear=True), \
            patch("core.logistica.credentials._valor_cfg", return_value=""):
            self.assertEqual(inst._oficina_id_real(), "")
        with patch.dict(os.environ, {"OFP_OFICINA_ID": "oficina-env"}, clear=True):
            self.assertEqual(inst._oficina_id_real(), "oficina-env")


class TestMenu(unittest.TestCase):
    def test_sem_atalho_logistica_no_menu_lateral(self):
        fake = object.__new__(menu.FrmMenu)
        fake.role = "VENDEDOR"
        fake.sidebar_buttons = Mock()
        fake.sidebar_buttons.winfo_exists.return_value = True
        fake.sidebar_buttons.winfo_children.return_value = []
        capturados = []
        fake.add_btn = lambda _pai, texto, comando, _cor: capturados.append((texto, comando))
        fake._reconstruir_botoes_menu()
        nomes = {cmd.__name__ for _txt, cmd in capturados}
        self.assertNotIn("abrir_logistica", nomes)

    def test_abrir_bloqueado_sem_licenca(self):
        fake = object.__new__(menu.FrmMenu)
        fake.role = "ADMIN"
        with patch("core.logistica.acesso.pode_abrir_interface_logistica", return_value=False), \
            patch("core.logistica.ui.FrmLogistica") as mock_janela, \
            patch.object(menu.messagebox, "showwarning") as mock_aviso:
            fake.abrir_logistica()
        mock_janela.assert_not_called()
        mock_aviso.assert_called_once()

    def test_abrir_liberado_com_licenca(self):
        fake = object.__new__(menu.FrmMenu)
        fake.role = "ADMIN"
        with patch("core.logistica.acesso.pode_abrir_interface_logistica", return_value=True), \
            patch("core.logistica.ui.FrmLogistica") as mock_janela:
            fake.abrir_logistica()
        mock_janela.assert_called_once_with(fake)


class TestI18n(unittest.TestCase):
    def test_chaves_log_ui_nos_tres_idiomas(self):
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "locales")
        dados = {}
        for nome in ("pt_BR.json", "en_US.json", "es_UY.json"):
            with open(os.path.join(base, nome), encoding="utf-8") as arq:
                dados[nome] = json.load(arq)
        chaves = {k for k in dados["pt_BR.json"] if k.startswith("log_ui_")}
        self.assertGreaterEqual(len(chaves), 30)
        for nome, d in dados.items():
            for chave in chaves:
                self.assertIn(chave, d, msg=f"{nome}:{chave}")
                campos_pt = {n for _l, n, _s, _c in string.Formatter().parse(dados["pt_BR.json"][chave]) if n}
                campos = {n for _l, n, _s, _c in string.Formatter().parse(d[chave]) if n}
                self.assertEqual(campos, campos_pt, msg=f"{nome}:{chave}")


if __name__ == "__main__":
    unittest.main()
