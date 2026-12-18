# -*- coding: utf-8 -*-
"""F4 Logistica: cofre DPAPI, credenciais por ambiente/oficina, UI de
conexao, autorizacao ME via Central (simulada) e propagacao de oficina_id.
Nenhuma credencial real; nenhuma chamada externa.
"""

import importlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import pytest  # noqa: E402

import config  # noqa: E402
import core.logistica.credentials as cred  # noqa: E402
import core.logistica.os_integration as integracao  # noqa: E402
import core.logistica.ui as ui_mod  # noqa: E402
from core.logistica import cofre  # noqa: E402
from core.logistica.providers.base import ErroProvedorLocal  # noqa: E402
from core.logistica.providers.melhor_envio import MelhorEnvioProvedor  # noqa: E402
from core.logistica.ui import FrmLogistica  # noqa: E402

SEGREDO = "chave-super-secreta-de-teste"


def _dpapi_ok():
    try:
        return cofre.proteger(b"x")
    except Exception:
        return None


class TestCofre(unittest.TestCase):
    def setUp(self):
        if _dpapi_ok() is None:
            self.skipTest("DPAPI indisponível nesta plataforma")
        self.tmp = tempfile.mkdtemp()
        self._env = patch.dict(os.environ, {"OFP_LOGISTICA_COFFRE_DIR": self.tmp})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_salvar_recuperar_e_nao_gravar_texto_puro(self):
        cofre.salvar_token("superfrete", "sandbox", "local", SEGREDO)
        self.assertEqual(
            cofre.obter_token("superfrete", "sandbox", "local"), SEGREDO
        )
        arquivos = os.listdir(self.tmp)
        self.assertEqual(len(arquivos), 1)
        bruto = open(os.path.join(self.tmp, arquivos[0]), "rb").read()
        self.assertNotIn(SEGREDO.encode(), bruto)

    def test_credencial_ausente_e_apagar(self):
        self.assertEqual(cofre.obter_token("superfrete", "sandbox", "local"), "")
        self.assertFalse(cofre.credencial_salva("superfrete", "sandbox", "local"))
        cofre.salvar_token("superfrete", "sandbox", "local", SEGREDO)
        self.assertTrue(cofre.apagar_token("superfrete", "sandbox", "local"))
        self.assertEqual(cofre.obter_token("superfrete", "sandbox", "local"), "")
        self.assertFalse(cofre.apagar_token("superfrete", "sandbox", "local"))

    def test_separacao_por_oficina_e_ambiente(self):
        cofre.salvar_token("superfrete", "sandbox", "oficina-a", "TOKEN-A")
        cofre.salvar_token("superfrete", "sandbox", "oficina-b", "TOKEN-B")
        cofre.salvar_token("superfrete", "producao", "oficina-a", "TOKEN-A-PROD")
        self.assertEqual(cofre.obter_token("superfrete", "sandbox", "oficina-a"), "TOKEN-A")
        self.assertEqual(cofre.obter_token("superfrete", "sandbox", "oficina-b"), "TOKEN-B")
        self.assertEqual(
            cofre.obter_token("superfrete", "producao", "oficina-a"), "TOKEN-A-PROD"
        )
        self.assertEqual(cofre.obter_token("superfrete", "producao", "oficina-b"), "")

    def test_token_vazio_rejeitado(self):
        with self.assertRaises(ValueError):
            cofre.salvar_token("superfrete", "sandbox", "local", "  ")

    def test_recuperacao_apos_reinicializacao_simulada(self):
        cofre.salvar_token("melhor_envio", "sandbox", "local", SEGREDO)
        importlib.reload(cofre)
        # Simula novo processo: relê somente do arquivo protegido em disco.
        self.assertEqual(
            cofre.obter_token("melhor_envio", "sandbox", "local"), SEGREDO
        )


class TestCredentials(unittest.TestCase):
    def setUp(self):
        if _dpapi_ok() is None:
            self.skipTest("DPAPI indisponível nesta plataforma")
        self.tmp = tempfile.mkdtemp()
        self._env = patch.dict(
            os.environ,
            {"OFP_LOGISTICA_COFFRE_DIR": self.tmp, "OFP_OFICINA_ID": "oficina-env"},
            clear=False,
        )
        self._env.start()
        self.addCleanup(self._env.stop)
        for nome in ("OFP_SUPERFRETE_TOKEN", "OFP_SUPERFRETE_AMBIENTE"):
            os.environ.pop(nome, None)

    def test_resolver_oficina_id_ordem_das_fontes(self):
        self.assertEqual(cred.resolver_oficina_id(), "oficina-env")
        with patch.dict(os.environ, {}, clear=True):
            mapa = {("logistica", "oficina_id"): "oficina-cfg"}
            with patch.object(cred, "_valor_cfg", side_effect=lambda s, c: mapa.get((s, c), "")):
                self.assertEqual(cred.resolver_oficina_id(), "oficina-cfg")
            mapa2 = {("central", "identificador_publico"): "oficina-central"}
            with patch.object(cred, "_valor_cfg", side_effect=lambda s, c: mapa2.get((s, c), "")):
                self.assertEqual(cred.resolver_oficina_id(), "oficina-central")

    def test_cofre_tem_precedencia_sobre_env(self):
        cred.salvar_token_local("superfrete", SEGREDO)
        with patch.dict(os.environ, {"OFP_SUPERFRETE_TOKEN": "token-do-env"}):
            self.assertEqual(cred.obter_token("superfrete", ambiente="sandbox"), SEGREDO)
            self.assertTrue(cred.credencial_disponivel("superfrete", ambiente="sandbox"))
            # Ambiente sem chave salva cai para env (legado de slot único).
            self.assertEqual(
                cred.obter_token("superfrete", ambiente="producao"), "token-do-env"
            )

    def test_apagar_token_local(self):
        cred.salvar_token_local("superfrete", SEGREDO, ambiente="sandbox")
        self.assertTrue(cred.credencial_local_salva("superfrete", ambiente="sandbox"))
        self.assertTrue(cred.apagar_token_local("superfrete", ambiente="sandbox"))
        self.assertFalse(cred.credencial_local_salva("superfrete", ambiente="sandbox"))


def _instancia_ui():
    inst = object.__new__(FrmLogistica)
    inst.master = SimpleNamespace(role="ADMIN")
    inst.lbl_mensagem = Mock()
    inst._lbl_estado_conexao = {"superfrete": Mock(), "melhor_envio": Mock()}
    inst._btn_conectar_provedor = {"superfrete": Mock(), "melhor_envio": Mock()}
    return inst


def _mensagem(inst):
    chamadas = inst.lbl_mensagem.configure.call_args_list
    return str(chamadas[-1].kwargs.get("text", "")) if chamadas else ""


class TestUIBytes(unittest.TestCase):
    def test_sem_campo_manual_de_token(self):
        inst = _instancia_ui()
        self.assertFalse(hasattr(inst, "_ent_chave_conexao"))
        self.assertFalse(hasattr(FrmLogistica, "_acao_salvar_chave"))
        self.assertFalse(hasattr(FrmLogistica, "_acao_desconectar_chave"))

    def test_conectar_superfrete_usa_oauth_central(self):
        inst = _instancia_ui()
        with patch("core.central.client.CentralClient") as mock_client, \
            patch("webbrowser.open") as abrir:
            mock_client.from_environment.return_value.oauth_autorizar.return_value = {
                "authorization_url": "https://sf/autorizar"
            }
            inst._acao_conectar_provider("superfrete")
        mock_client.from_environment.return_value.oauth_autorizar.assert_called_once_with(
            "superfrete"
        )
        abrir.assert_called_once_with("https://sf/autorizar")

    def test_conectar_sem_identidade_central_nao_abre_navegador(self):
        from core.central.client import CentralClientError

        inst = _instancia_ui()
        with patch("core.central.client.CentralClient") as mock_client, \
            patch("webbrowser.open") as abrir:
            mock_client.from_environment.side_effect = CentralClientError(
                "URL do backend central não configurada."
            )
            inst._acao_conectar_provider("superfrete")
        abrir.assert_not_called()

    def test_desconectar_revoga_na_central(self):
        inst = _instancia_ui()
        inst._atualizar_status_conexoes = Mock()
        with patch("core.central.client.CentralClient") as mock_client:
            inst._acao_desconectar_provider("superfrete")
        mock_client.from_environment.return_value.oauth_revogar.assert_called_once_with(
            "superfrete"
        )


class TestOAuthSimulado(unittest.TestCase):
    def test_callback_simulado_token_central_consumido_pelo_provedor(self):
        # Callback na Central já coberto em test_central_oauth; aqui o consumo:
        prov = MelhorEnvioProvedor(oficina_id="oficina-1")
        with patch("core.logistica.providers.melhor_envio.GerenciadorOAuth") as mock_oauth:
            mock_oauth.return_value.obter_token_acesso.return_value = "token-central"
            self.assertEqual(prov._obter_token(), "token-central")

    def test_token_expirado_renovado_pela_central_simulada(self):
        prov = MelhorEnvioProvedor(oficina_id="oficina-1")
        with patch("core.logistica.providers.melhor_envio.GerenciadorOAuth") as mock_oauth:
            # obter_token_acesso renova internamente quando expirado (test_central_oauth).
            mock_oauth.return_value.obter_token_acesso.return_value = "token-renovado"
            self.assertEqual(prov._obter_token(), "token-renovado")

    def test_sem_conexao_central_orienta_reconectar(self):
        prov = MelhorEnvioProvedor(oficina_id="oficina-1")
        with patch("core.logistica.providers.melhor_envio.GerenciadorOAuth") as mock_oauth, \
            patch("core.logistica.providers.base.exigir_licenca_logistica", lambda: None):
            mock_oauth.return_value.obter_token_acesso.return_value = None
            with self.assertRaises(ErroProvedorLocal) as cm:
                prov._headers()
        self.assertIn("não configurado", str(cm.exception))


@pytest.fixture
def banco_f4(monkeypatch, tmp_path):
    caminho = tmp_path / "oficina-f4.db"

    def abrir():
        conn = sqlite3.connect(caminho)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    monkeypatch.setattr(config, "get_db_connection", abrir)
    monkeypatch.setattr(
        config, "obter_status_acesso_centralizado",
        lambda: {"licenca_ativa": True, "bloqueada": False, "tipo": "MENSAL"},
    )
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda _r: True)
    import core.logistica.acesso as log_acesso

    monkeypatch.setattr(log_acesso, "pode_acessar_logistica", lambda _r: True)
    with abrir() as conn:
        conn.execute(
            """CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
                status TEXT, status_entrega TEXT, valor_total REAL,
                sinal REAL DEFAULT 0, saldo REAL DEFAULT 0, data TEXT,
                data_finalizacao TEXT, data_entrega TEXT, itens_detalhes TEXT,
                dados_adicionais TEXT)"""
        )
        conn.execute(
            """CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT)"""
        )
        conn.execute("CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)")
        equipamentos = [{
            "equipamento": "CARRETILHA", "defeito": "TRAVA",
            "itens": [["SERVIÇO", "1", "100.0", "100.0", "ATIVO"]],
            "opcional": 0, "frete": 0, "desconto": 0, "prazo": "7 dias", "obs": "",
        }]
        adicionais = {"cliente_endereco": "Rua Teste, 10 - CEP 12345-678",
                      "equipamentos": equipamentos}
        conn.execute(
            """INSERT INTO orcamentos_aguardo (
                id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                resumo_equipamento_defeito, status, valor_total, data,
                itens_detalhes, dados_adicionais)
               VALUES (701, 'CLIENTE', '11999999999', 'CARRETILHA', 'TRAVA',
                       'CARRETILHA - TRAVA', 'APROVADO', 100, '01/12/2026', ?, ?)""",
            (json.dumps(equipamentos[0]["itens"]), json.dumps(adicionais)),
        )
        conn.commit()
    from core.logistica import migration as log_migration

    log_migration.garantir_estrutura_logistica()
    return caminho


def test_propagacao_oficina_id_real_na_contratacao_os(banco_f4, monkeypatch):
    monkeypatch.setenv("OFP_OFICINA_ID", "oficina-real-f4")
    capturado = {}

    def contratador(envio):
        capturado.update(envio)
        return {
            "provider": "superfrete", "provider_shipment_id": "ped-1",
            "transportadora": "T", "servico": "SEDEX", "codigo_rastreio": "BR1",
            "tracking_url": "https://rastreio/BR1", "valor_cotado": 25.5,
            "valor_cobrado_cliente": 30, "custo_real_transportadora": 25.5,
            "resultado_frete": 4.5, "status_envio": "CONTRATADO",
            "payload_json": {},
        }

    integracao.contratar_frete_os(
        701, "ADMIN", "equip-0",
        {"provider": "superfrete", "provider_quote_id": "q1", "transportadora": "T",
         "servico": "SEDEX", "valor_cotado": 25.5, "prazo_dias": 3, "service_id": 1},
        {"volumes": [{"peso_kg": 0.5, "altura_cm": 10, "largura_cm": 20, "comprimento_cm": 30}],
         "remetente": {"name": "Oficina", "postal_code": "07000-000"},
         "destinatario": {"name": "Cliente", "postal_code": "12345-678"},
         "valor_segurado": 100},
        30, contratador=contratador,
    )
    assert capturado["oficina_id"] == "oficina-real-f4"
    assert capturado["oficina_id"] != str(capturado["os_id"])  # nunca o ID da O.S.


def test_fonte_pdv_integration_propaga_oficina_id():
    caminho = os.path.join(sys_path, "core", "logistica", "pdv_integration.py")
    with open(caminho, encoding="utf-8") as arq:
        fonte = arq.read()
    trecho = fonte[fonte.index("def contratar_frete_pdv"):]
    bloco_envio = trecho[: trecho.index('"oficina_id"') + 60]
    assert "resolver_oficina_id()" in bloco_envio


class TestI18nF4(unittest.TestCase):
    def test_chaves_log_con_nos_tres_idiomas(self):
        import string

        base = os.path.join(sys_path, "locales")
        dados = {}
        for nome in ("pt_BR.json", "en_US.json", "es_UY.json"):
            with open(os.path.join(base, nome), encoding="utf-8") as arq:
                dados[nome] = json.load(arq)
        chaves = {k for k in dados["pt_BR.json"] if k.startswith("log_con_")}
        self.assertGreaterEqual(len(chaves), 13)
        for nome, d in dados.items():
            for chave in chaves:
                self.assertIn(chave, d, msg=f"{nome}:{chave}")
                campos_pt = {n for _l, n, _s, _c in string.Formatter().parse(dados["pt_BR.json"][chave]) if n}
                campos = {n for _l, n, _s, _c in string.Formatter().parse(d[chave]) if n}
                self.assertEqual(campos, campos_pt, msg=f"{nome}:{chave}")


if __name__ == "__main__":
    unittest.main()
