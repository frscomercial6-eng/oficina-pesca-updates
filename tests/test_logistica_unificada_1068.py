# -*- coding: utf-8 -*-
"""Unificação FRS Logística 1.0.68: ContextoLogistica PDV/O.S., despacho
cotar/contratar/rastrear, credenciais centralizadas em Dados da Oficina e
remoção do atalho de logística do menu. Sem Tk e sem rede.
"""

import inspect
import json
import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import menu  # noqa: E402
import tela_os  # noqa: E402
from core.logistica import ui as ui_mod  # noqa: E402
from core.logistica.ui import ContextoLogistica, FrmLogistica  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent

COT = {
    "provider": "superfrete",
    "transportadora": "Correios",
    "servico": "PAC",
    "valor_cotado": 25.5,
    "prazo_dias": 5,
    "service_id": 11,
}

ENVIO = {
    "id": 7,
    "provider": "superfrete",
    "provider_shipment_id": "SF1",
    "status_envio": "CONTRATADO",
    "codigo_rastreio": "BR123",
    "label_url": "https://exemplo/e.pdf",
}


def _entry(texto):
    entry = Mock()
    entry.get.return_value = texto
    return entry


def _instancia_pdv(pdv_ref, envio_atual=None):
    inst = object.__new__(FrmLogistica)
    inst.master = SimpleNamespace(role="ADMIN", _oficina_id="oficina-real-1")
    inst._contexto = ContextoLogistica.do_pdv(
        pdv_ref,
        cliente={
            "id": 9,
            "nome": "Cliente PDV",
            "telefone": "11999999999",
            "cep": "01310100",
            "rua": "Av. Paulista",
            "numero": "1000",
            "bairro": "Bela Vista",
            "cidade": "São Paulo",
            "estado": "SP",
        },
        remetente={"cep": "20040002"},
        valor_total=250.0,
        envio_atual=envio_atual,
        venda_ref="venda-1",
    )
    inst._cliente_logistica_id = None
    inst._cliente_nome = ""
    inst._cliente_telefone = ""
    inst._status_resolver_original = None
    inst._os_resultado = None
    inst._selecao_conteudo = {"equipamentos": []}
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
    inst.ent_volumes = _entry("1")
    inst.ent_valor_cobrado = _entry("40,00")
    inst.ent_cep_origem = _entry("20040002")
    inst.ent_cep_destino = _entry("01310100")
    inst.lbl_mensagem = Mock()
    inst.area_resultados = Mock()
    inst.area_resultados.winfo_children.return_value = []
    for nome in ("btn_cotar", "btn_etiqueta", "btn_rastrear", "btn_visualizar", "btn_imprimir"):
        setattr(inst, nome, Mock())
    inst.btn_cancelar = None
    return inst


class TestContexto(unittest.TestCase):
    def test_fabricas(self):
        ctx_os = ContextoLogistica.da_os(501, cliente={"nome": "Cli"})
        self.assertEqual(ctx_os.origem, "os")
        self.assertEqual(ctx_os.os_id, 501)
        pdv_ref = object()
        ctx_pdv = ContextoLogistica.do_pdv(pdv_ref, cliente={"nome": "C"})
        self.assertEqual(ctx_pdv.origem, "pdv")
        self.assertIs(ctx_pdv.pdv_ref, pdv_ref)

    def test_pdv_carrega_contexto_sem_pesquisa(self):
        inst = _instancia_pdv(object(), envio_atual=ENVIO)
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True):
            inst._carregar_contexto_inicial()
        self.assertEqual(inst._cliente_nome, "Cliente PDV")
        self.assertEqual(inst._cliente_logistica_id, 9)
        self.assertEqual(inst._os_resultado["os"]["valor_total"], 250.0)
        self.assertEqual(inst._os_resultado["cliente_endereco"]["cep"], "01310100")
        self.assertEqual(inst._os_resultado["envios"], [ENVIO])
        self.assertEqual(inst._ultimo_envio, ENVIO)

    def test_os_preenche_e_consulta_automaticamente(self):
        inst = object.__new__(FrmLogistica)
        inst._contexto = ContextoLogistica.da_os(
            501, cliente={"id": 9, "nome": "Cliente OS"}
        )
        inst.ent_os = Mock()
        inst.consultar_os = Mock()
        inst._carregar_contexto_inicial()
        inst.ent_os.insert.assert_called_once_with(0, "501")
        inst.consultar_os.assert_called_once_with()


class TestDespachoPdv(unittest.TestCase):
    def test_cotar_usa_pdv_e_nao_os(self):
        pdv_ref = SimpleNamespace(_cotar_frete_pdv=Mock(return_value=[COT]))
        inst = _instancia_pdv(pdv_ref)
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True):
            inst._carregar_contexto_inicial()
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod, "cotar_fretes_os") as mock_os, \
            patch.object(FrmLogistica, "_renderizar_cotacoes", lambda self: None):
            inst._acao_cotar_frete()
        pdv_ref._cotar_frete_pdv.assert_called_once()
        mock_os.assert_not_called()
        self.assertEqual(inst._cotacoes, [COT])

    def test_contratar_usa_pdv_e_recupera_envio(self):
        pdv_ref = SimpleNamespace(
            _cotar_frete_pdv=Mock(return_value=[COT]),
            _contratar_frete_pdv=Mock(return_value={"envio_id": 7, "operation_id": "op-1"}),
        )
        inst = _instancia_pdv(pdv_ref)
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True):
            inst._carregar_contexto_inicial()
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(FrmLogistica, "_renderizar_cotacoes", lambda self: None):
            inst._acao_cotar_frete()
        inst._ao_selecionar_cotacao(0)
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch.object(ui_mod.messagebox, "askyesno", return_value=True), \
            patch.object(ui_mod, "contratar_frete_os") as mock_os, \
            patch("core.logistica.repository.obter_envio", return_value=dict(ENVIO)) as mock_obter:
            inst._acao_gerar_etiqueta()
        pdv_ref._contratar_frete_pdv.assert_called_once()
        args = pdv_ref._contratar_frete_pdv.call_args.args
        self.assertEqual(args[0], COT)
        self.assertEqual(args[2], "20040002")
        self.assertEqual(args[3], "01310100")
        self.assertEqual(args[4], 40.0)
        mock_os.assert_not_called()
        mock_obter.assert_called_once_with(7)
        self.assertEqual(inst._ultimo_envio["provider_shipment_id"], "SF1")
        # Sem nova seleção, não contrata de novo.
        inst._acao_gerar_etiqueta()
        self.assertEqual(pdv_ref._contratar_frete_pdv.call_count, 1)

    def test_rastrear_usa_generico_pdv(self):
        pdv_ref = SimpleNamespace()
        inst = _instancia_pdv(pdv_ref, envio_atual=ENVIO)
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True):
            inst._carregar_contexto_inicial()
        with patch.object(ui_mod, "pode_abrir_interface_logistica", return_value=True), \
            patch("core.logistica.frete.rastrear_envio", return_value={
                "status": "EM_TRANSITO", "codigo_rastreio": "BR123", "eventos": [{}],
            }) as mock_rast, \
            patch("core.logistica.repository.atualizar_status_envio"), \
            patch.object(ui_mod, "consultar_rastreamento_os") as mock_os:
            inst._acao_rastrear()
        mock_rast.assert_called_once()
        consulta = mock_rast.call_args.args[0]
        self.assertEqual(consulta["provider_shipment_id"], "SF1")
        mock_os.assert_not_called()


class TestUrlCentral(unittest.TestCase):
    def _cfg_fake(self, url):
        class Cfg:
            def get(self, secao, chave, fallback=""):
                return url if (secao, chave) == ("central", "base_url") else fallback

        return Cfg()

    def test_sem_identidade_usa_url_oficial(self):
        import tempfile

        import config as config_mod

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(config_mod, "DIRETORIO_DADOS", tmp), \
                patch.object(config_mod, "_ler_cfg", lambda: self._cfg_fake("https://central.example.test")), \
                patch.dict(os.environ, {}, clear=True):
                cfg = config_mod.obter_configuracao_central_desktop()
        self.assertEqual(cfg["base_url"], config_mod.URL_CENTRAL_OFICIAL)
        self.assertTrue(cfg["base_url"].startswith("https://"))
        self.assertEqual(cfg["installation_public_id"], "")

    def test_cfg_desenvolvimento_valido_preservado(self):
        import tempfile

        import config as config_mod

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(config_mod, "DIRETORIO_DADOS", tmp), \
                patch.object(config_mod, "_ler_cfg", lambda: self._cfg_fake("https://staging.meuapp.com.br")), \
                patch.dict(os.environ, {}, clear=True):
                cfg = config_mod.obter_configuracao_central_desktop()
        self.assertEqual(cfg["base_url"], "https://staging.meuapp.com.br")

    def test_env_desenvolvimento_preservado(self):
        import tempfile

        import config as config_mod

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(config_mod, "DIRETORIO_DADOS", tmp), \
                patch.object(config_mod, "_ler_cfg", lambda: self._cfg_fake("")), \
                patch.dict(os.environ, {"OFP_CENTRAL_URL": "http://localhost:8000/"}, clear=True):
                cfg = config_mod.obter_configuracao_central_desktop()
        self.assertEqual(cfg["base_url"], "http://localhost:8000")

    def test_identidade_provisionada_tem_prioridade(self):
        import tempfile

        import config as config_mod

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "central_identity.json").write_text(
                json.dumps(
                    {
                        "base_url": "https://central.identidade.com",
                        "installation_public_id": "IDP-TESTE",
                        "installation_credential": "cred-teste",
                        "device_fingerprint": "FP-TESTE",
                        "session_version": 2,
                    }
                ),
                encoding="utf-8",
            )
            with patch.object(config_mod, "DIRETORIO_DADOS", tmp), \
                patch.dict(os.environ, {}, clear=True):
                cfg = config_mod.obter_configuracao_central_desktop()
        self.assertEqual(cfg["base_url"], "https://central.identidade.com")
        self.assertEqual(cfg["installation_public_id"], "IDP-TESTE")
        self.assertEqual(cfg["session_version"], 2)

    def test_central_client_monta_url_oficial(self):
        from core.central.client import CentralClient

        cliente = CentralClient("https://oficina-pesca-updates2-4.onrender.com/")
        self.assertEqual(
            cliente.base_url, "https://oficina-pesca-updates2-4.onrender.com"
        )


class TestCredenciaisDadosOficina(unittest.TestCase):
    def _fake_status(self):
        fake = object.__new__(menu.FrmDadosOficina)
        fake._lbl_status_frete = {"superfrete": Mock(), "melhor_envio": Mock()}
        btn_sf = Mock()
        btn_sf.winfo_ismapped.return_value = False
        btn_me = Mock()
        btn_me.winfo_ismapped.return_value = False
        fake._btn_conectar_frete = {"superfrete": btn_sf, "melhor_envio": btn_me}
        fake._status_frete_em_execucao = False
        fake._licenca_comercial = None
        fake.winfo_exists = Mock(return_value=True)

        def _after(ms, func, *args):
            if ms == 0:
                func(*args)

        fake.after = Mock(side_effect=_after)
        return fake, btn_sf, btn_me

    def _aguardar_frete(self, fake, timeout=3.0):
        fim = time.monotonic() + timeout
        while getattr(fake, "_status_frete_em_execucao", False) and time.monotonic() < fim:
            time.sleep(0.01)
        return fake

    def test_status_simples_conectado_e_nao(self):
        fake, btn_sf, btn_me = self._fake_status()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "sandbox"},
            {"provider": "melhor_envio", "status": "revogado", "ambiente": "sandbox"},
        ]
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._atualizar_status_frete_dados()
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        txt_me = fake._lbl_status_frete["melhor_envio"].configure.call_args.kwargs["text"]
        # Sandbox ativo NÃO significa Produção conectada → "Não conectado"
        self.assertEqual(txt_sf, "Não conectado")
        # Melhor Env�o não tem conexão ativa
        self.assertEqual(txt_me, "Não conectado")
        # Botões sempre visíveis (grid chamado)
        btn_sf.grid.assert_called_once()
        btn_me.grid.assert_called_once()
        # Texto do botão: "Conectar" quando Produção não conectada
        btn_sf.configure.assert_any_call(
            text="Conectar SuperFrete"
        )
        btn_me.configure.assert_any_call(
            text="Conectar Melhor Envio"
        )

    def test_producao_conectada_mostra_conectado_e_reconectar(self):
        """Produção conectada mostra 'Conectado' e botão 'Reconectar'."""
        fake, btn_sf, btn_me = self._fake_status()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "producao"},
        ]
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._atualizar_status_frete_dados()
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        self.assertEqual(txt_sf, "Conectado")
        btn_sf.configure.assert_any_call(
            text="Reconectar SuperFrete"
        )

    def test_sandbox_nao_prod_conectado(self):
        """Somente Sandbox conectado nunca exibe 'Conectado' nem 'Reconectar'."""
        fake, btn_sf, _btn_me = self._fake_status()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "sandbox"},
        ]
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._atualizar_status_frete_dados()
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        self.assertEqual(txt_sf, "Não conectado")
        btn_sf.configure.assert_any_call(
            text="Conectar SuperFrete"
        )

    def _fake_polling(self):
        fake = object.__new__(menu.FrmDadosOficina)
        fake._lbl_status_frete = {"superfrete": Mock(), "melhor_envio": Mock()}
        btn_sf = Mock()
        btn_sf.winfo_ismapped.return_value = False
        btn_me = Mock()
        btn_me.winfo_ismapped.return_value = False
        fake._btn_conectar_frete = {"superfrete": btn_sf, "melhor_envio": btn_me}
        fake._status_frete_em_execucao = False
        fake._licenca_comercial = None
        fake.winfo_exists = Mock(return_value=True)

        def _after(ms, func, *args):
            if ms == 0:
                func(*args)

        fake.after = Mock(side_effect=_after)
        fake._status_frete_polling_ativo = False
        fake._status_frete_polling_vezes = 0
        fake._status_frete_ultima_atualizacao = 0.0
        return fake, btn_sf, btn_me

    def test_oauth_concluido_aberto_atualiza_conectado(self):
        """OAuth concluído com a tela aberta: o polling atualiza para 'Conectado'."""
        fake, btn_sf, _btn_me = self._fake_polling()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "producao"},
        ]
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._iniciar_polling_status_frete()
            fake._polling_status_frete()
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        self.assertEqual(txt_sf, "Conectado")
        btn_sf.configure.assert_any_call(text="Reconectar SuperFrete")
        # polling continua agendado (não bloqueia a interface)
        fake.after.assert_called()

    def test_oauth_cancelado_mantem_nao_conectado(self):
        """OAuth cancelado/reprovado: o polling mantém "Não conectado"."""
        fake, btn_sf, _btn_me = self._fake_polling()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "revogado", "ambiente": "producao"},
        ]
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._iniciar_polling_status_frete()
            fake._polling_status_frete()
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        self.assertEqual(txt_sf, "Não conectado")
        btn_sf.configure.assert_any_call(text="Conectar SuperFrete")

    def test_foco_sem_conexao_persistida_nao_mostra_conectado(self):
        """Retorno do navegador sem conexão persistida não gera falso positivo."""
        fake, btn_sf, _btn_me = self._fake_polling()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "sandbox"},
        ]
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._on_foco_dados_oficina()
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        self.assertEqual(txt_sf, "Não conectado")
        btn_sf.configure.assert_any_call(text="Conectar SuperFrete")

    def test_polling_sandbox_sem_producao_mantem_nao_conectado(self):
        """Polling com Sandbox ativo e sem Produção mantém 'Não conectado'."""
        fake, btn_sf, _btn_me = self._fake_polling()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = [
            {"provider": "superfrete", "status": "ativo", "ambiente": "sandbox"},
        ]
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._iniciar_polling_status_frete()
            fake._polling_status_frete()
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        self.assertEqual(txt_sf, "Não conectado")
        btn_sf.configure.assert_any_call(text="Conectar SuperFrete")

    def test_polling_para_apos_maximo_e_reiniciar(self):
        """Polling para após o máximo de verificações e pode reiniciar."""
        fake, _btn_sf, _btn_me = self._fake_polling()
        cliente = Mock()
        cliente.oauth_conexoes.return_value = []
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.return_value = cliente
            fake._iniciar_polling_status_frete()
            for _ in range(20):
                fake._polling_status_frete()
            self.assertFalse(fake._status_frete_polling_ativo)
            fake.after.reset_mock()
            fake._iniciar_polling_status_frete()
            self.assertTrue(fake._status_frete_polling_ativo)
            fake.after.assert_any_call(15000, fake._polling_status_frete)

    def test_conectar_inicia_polling_de_status(self):
        """Ao clicar Conectar, o polling de status é iniciado."""
        fake = object.__new__(menu.FrmDadosOficina)
        fake.after = Mock()
        cliente = Mock()
        cliente.oauth_autorizar.return_value = {
            "authorization_url": "https://auth.exemplo/authorize"
        }
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.exigir_licenca_logistica"), \
            patch("webbrowser.open"), \
            patch.object(menu.messagebox, "showinfo"):
            mock_cls.from_environment.return_value = cliente
            fake._conectar_frete_dados("superfrete")
        self.assertTrue(fake._status_frete_polling_ativo)
        fake.after.assert_any_call(15000, fake._polling_status_frete)

    def test_status_central_indisponivel_mostra_nao_conectado(self):
        fake, btn_sf, _btn_me = self._fake_status()
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.logistica_liberada", return_value=True):
            mock_cls.from_environment.side_effect = Exception("indisponível")
            fake._atualizar_status_frete_dados()  # não levanta
            self._aguardar_frete(fake)
        txt_sf = fake._lbl_status_frete["superfrete"].configure.call_args.kwargs["text"]
        self.assertEqual(txt_sf, "Não conectado")
        btn_sf.grid.assert_called_once()

    def test_conectar_inicia_oauth_do_provedor(self):
        fake = object.__new__(menu.FrmDadosOficina)
        fake.after = Mock()
        cliente = Mock()
        cliente.oauth_autorizar.return_value = {
            "authorization_url": "https://auth.exemplo/authorize"
        }
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch("core.logistica.acesso.exigir_licenca_logistica"), \
            patch("webbrowser.open") as abrir, \
            patch.object(menu.messagebox, "showinfo"):
            mock_cls.from_environment.return_value = cliente
            fake._conectar_frete_dados("melhor_envio")
        cliente.oauth_autorizar.assert_called_once_with("melhor_envio")
        abrir.assert_called_once_with("https://auth.exemplo/authorize")

    def test_conectar_falha_mensagem_amigavel_sem_detalhe_tecnico(self):
        fake = object.__new__(menu.FrmDadosOficina)
        fake.after = Mock()
        cliente = Mock()
        cliente.oauth_autorizar.side_effect = Exception(
            "URL do backend central não configurada."
        )
        with patch("core.central.client.CentralClient") as mock_cls, \
            patch.object(menu.messagebox, "showwarning") as aviso, \
            patch.object(menu.messagebox, "showinfo") as info:
            mock_cls.from_environment.return_value = cliente
            fake._conectar_frete_dados("superfrete")  # não levanta
        aviso.assert_called_once()
        mensagem = str(aviso.call_args.args[1])
        self.assertNotIn("backend central", mensagem.lower())
        self.assertNotIn("url", mensagem.lower())
        info.assert_not_called()

    def test_secao_sem_tokens_ambiente_ou_botoes_manuais(self):
        texto_menu = (RAIZ / "menu.py").read_text(encoding="utf-8")
        self.assertNotIn("dados_frete_token_ph", texto_menu)
        self.assertNotIn("_salvar_token_frete", texto_menu)
        self.assertNotIn("_apagar_token_frete", texto_menu)
        self.assertNotIn("_ent_token_frete", texto_menu)
        self.assertNotIn("_var_ambiente_frete", texto_menu)
        self.assertNotIn("dados_frete_desc", texto_menu)


class TestEntradas(unittest.TestCase):
    def test_sem_atalho_menu_logistica(self):
        texto = (RAIZ / "menu.py").read_text(encoding="utf-8")
        self.assertNotIn("t('menu_logistica')", texto)
        self.assertNotIn('t("menu_logistica")', texto)
        self.assertIn("def abrir_logistica(self):", texto)

    def test_frm_logistica_sem_botoes_conexao(self):
        fonte = inspect.getsource(FrmLogistica._construir_interface)
        self.assertNotIn("_acao_conectar_provider(p)", fonte)
        self.assertNotIn("_acao_desconectar_provider(p)", fonte)
        self.assertIn("log_con_gerenciar_dados_oficina", fonte)

    def test_os_abre_compartilhada_com_contexto(self):
        fake = object.__new__(tela_os.FrmOS)
        fake.master = SimpleNamespace(role="ADMIN")
        fake.role = "ADMIN"
        fake.num_oc = 501
        fake._orcamento_em_edicao = True
        fake._cliente_os_id = 9
        fake.txt_cliente = _entry("Cliente X")
        with patch("core.logistica.acesso.pode_abrir_interface_logistica", return_value=True), \
            patch("core.logistica.ui.FrmLogistica") as mock_janela:
            fake._abrir_logistica_compartilhada()
        mock_janela.assert_called_once()
        contexto = mock_janela.call_args.args[1]
        self.assertEqual(contexto.origem, "os")
        self.assertEqual(contexto.os_id, 501)
        self.assertEqual(contexto.cliente.get("nome"), "Cliente X")
        self.assertEqual(contexto.cliente.get("id"), 9)

    def test_chaves_i18n_nos_tres_idiomas(self):
        chaves = [
            "log_ctx_titulo_pdv",
            "log_ctx_titulo_os",
            "log_ctx_cep_origem",
            "log_ctx_cep_destino",
            "log_ctx_pdv_carregado",
            "log_con_gerenciar_dados_oficina",
            "dados_frete_titulo",
            "dados_frete_status_nao",
            "dados_frete_status_sim",
            "dados_frete_erro_conectar",
        ]
        for nome in ("pt_BR.json", "en_US.json", "es_UY.json"):
            dados = json.loads((RAIZ / "locales" / nome).read_text(encoding="utf-8"))
            for chave in chaves:
                self.assertIn(chave, dados, msg=f"{nome}:{chave}")


if __name__ == "__main__":
    unittest.main()
