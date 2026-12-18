# -*- coding: utf-8 -*-
"""FASE 6A — recuperação cirúrgica da tela O.S.

Cobre: cliente (nome, não dicionário), saldo real por recebimentos, aprovação
com canal/intervalo registrada no histórico dentro da transação, reabertura,
guardas do FRETE (sem nova cotação quando já há envio) e Busca Vista dinâmica
Maruri/Albatroz com fixtures (sem rede externa).
"""
from __future__ import annotations

import inspect
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import busca_vista_fontes as fontes
import core.os_repository as os_repository
import tela_os


class _Entry:
    def __init__(self, value: str = ""):
        self.value = value

    def get(self, *_args, **_kwargs):
        return self.value

    def delete(self, *_args, **_kwargs):
        self.value = ""

    def insert(self, _index, value):
        self.value = value


class _Label:
    def __init__(self):
        self.text = ""

    def configure(self, **kwargs):
        if "text" in kwargs:
            self.text = kwargs["text"]


class _ConnectionContext:
    def __init__(self, path: str):
        self.path = path
        self.conn = None

    def __enter__(self):
        self.conn = sqlite3.connect(self.path)
        return self.conn

    def __exit__(self, _exc_type, _exc, _tb):
        if self.conn is not None:
            self.conn.close()


class _ConnectionFactory:
    def __init__(self, path: str):
        self.path = path

    def __call__(self):
        return _ConnectionContext(self.path)


class TestClienteEBuilderMP(unittest.TestCase):
    def _fake(self, dados):
        fake = object.__new__(tela_os.FrmOS)
        fake._dados_precarregados = dados
        fake.txt_cliente = _Entry()
        fake.txt_equip = _Entry()
        fake.txt_defeito = _Entry()
        fake.atualizar_identificacao_documento = lambda *_a, **_k: None
        return fake

    def test_cliente_dicionario_exibe_apenas_o_nome(self):
        fake = self._fake(
            {
                "cliente": {"nome": "Maria Silva", "whatsapp": "11999999999"},
                "equipamento": "akita 2",
                "defeito": "freio",
            }
        )
        fake._aplicar_dados_precarregados()
        self.assertEqual(fake.txt_cliente.get(), "MARIA SILVA")
        self.assertEqual(fake.txt_equip.get(), "AKITA 2")

    def test_cliente_string_permanece(self):
        fake = self._fake({"cliente": "joao souza"})
        fake._aplicar_dados_precarregados()
        self.assertEqual(fake.txt_cliente.get(), "JOAO SOUZA")

    def test_montar_manutencao_preventiva_estrutura(self):
        fake = object.__new__(tela_os.FrmOS)
        mp = fake._montar_manutencao_preventiva(
            canal="telefone", tipo_intervalo="12_meses", meses=None
        )
        self.assertEqual(mp["aprovacao"]["canal"], "telefone")
        self.assertTrue(mp["aprovacao"]["data_hora"])
        self.assertEqual(mp["manutencao"]["tipo_intervalo"], "12_meses")
        self.assertIsNone(mp["manutencao"]["proxima_revisao"])


class TestSaldoReal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "saldo.db")
        conn = sqlite3.connect(self.path)
        conn.execute(
            "CREATE TABLE orcamentos_aguardo (id INTEGER PRIMARY KEY, cliente TEXT, "
            "status TEXT, dados_adicionais TEXT)"
        )
        conn.execute(
            "CREATE TABLE fluxo_caixa (id INTEGER PRIMARY KEY, data TEXT, "
            "descricao TEXT, tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT)"
        )
        dados = {
            "equipamentos": [
                {
                    "itens": [["ROLAMENTO", 1, 100.0, "100.00", "ATIVO"]],
                    "opcional": 20.0,
                    "frete": 10.0,
                    "desconto": 30.0,
                }
            ]
        }
        conn.execute(
            "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) "
            "VALUES (501, 'CLIENTE', 'APROVADO', ?)",
            (json.dumps(dados),),
        )
        conn.execute(
            "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) "
            "VALUES ('09/12/2026', 'O.S. 501 - CLIENTE [APROVACAO] [PIX]', 'ENTRADA', 40.0, "
            "'ORDEM DE SERVICO', 'PIX')"
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_saldo_com_total_informado(self):
        with patch.object(
            os_repository, "get_db_connection", _ConnectionFactory(self.path)
        ):
            saldo = tela_os.calcular_saldo_pendente_por_recebimentos(501, 200.0)
        self.assertEqual(saldo, 160.0)

    def test_saldo_com_total_persistido(self):
        with patch.object(
            os_repository, "get_db_connection", _ConnectionFactory(self.path)
        ):
            saldo = tela_os.calcular_saldo_pendente_por_recebimentos(501)
        # total persistido: 100 (itens) + 20 (opcional) + 10 (frete) − 30 (desconto) = 100
        self.assertEqual(saldo, 60.0)


class TestAprovacaoCanal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "aprov.db")
        conn = sqlite3.connect(self.path)
        conn.execute(
            "CREATE TABLE orcamentos_aguardo (id INTEGER PRIMARY KEY, cliente TEXT, "
            "status TEXT, dados_adicionais TEXT)"
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def _fake(self, confirmacao):
        fake = SimpleNamespace(
            num_oc=501,
            master=SimpleNamespace(usuario="tester"),
            var_pagamento=SimpleNamespace(set=lambda _valor: None),
            on_save_callback=Mock(),
            gerar_documento_pdf=lambda *_a, **_k: None,
        )
        fake._dialogo_confirmacao_aprovacao = lambda: confirmacao
        fake._montar_manutencao_preventiva = MethodType(
            tela_os.FrmOS._montar_manutencao_preventiva, fake
        )
        selecionado = {}

        def _selecionar(total=None, saldo_devido=None):
            selecionado["total"] = total
            selecionado["saldo_devido"] = saldo_devido
            return {
                "condicao": "100%_total",
                "metodo": "PIX",
                "pagamentos": [("PIX", 100.0)],
                "operation_id": "op-6a",
            }

        fake._selecionar_pagamento_simples = _selecionar
        fake._selecionado = selecionado
        fake._normalizar_forma_pagamento = lambda _valor: "100%_total"
        fake._lancar_financeiro_pos_aprovacao = Mock()

        def _salvar(**kwargs):
            cursor = kwargs["cursor"]
            cursor.execute(
                "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) "
                "VALUES (501, 'CLIENTE TESTE', 'APROVADO', '{}')"
            )
            return {"status": "APROVADO", "dados_adicionais": "{}"}

        fake.salvar_documento = _salvar
        return fake

    def _rodar_aprovacao(self, fake):
        historico_kwargs = {}

        def _historico(**kwargs):
            historico_kwargs.update(kwargs)

        with patch.object(
            tela_os, "get_db_connection", _ConnectionFactory(self.path)
        ), patch.object(
            tela_os, "obter_status_anterior_os", return_value="AGUARDANDO"
        ), patch.object(
            tela_os,
            "calcular_saldo_pendente_por_recebimentos",
            return_value=100.0,
        ), patch.object(
            tela_os, "registrar_historico_os", side_effect=_historico
        ), patch.object(tela_os.messagebox, "showerror"):
            tela_os.FrmOS.aprovar_os(fake, 100.0, "Cliente Teste")
        return historico_kwargs

    def test_aprovacao_registra_canal_intervalo_e_saldo_devido(self):
        fake = self._fake(
            {"canal": "telefone", "tipo_intervalo": "12_meses", "meses": None}
        )
        historico = self._rodar_aprovacao(fake)

        self.assertEqual(fake._selecionado["saldo_devido"], 100.0)
        self.assertIn("canal: telefone", historico["detalhes"])
        self.assertIn("intervalo: 12_meses", historico["detalhes"])
        mp = json.loads(historico["manutencao_preventiva"])
        self.assertEqual(mp["aprovacao"]["canal"], "telefone")
        self.assertTrue(mp["aprovacao"]["data_hora"])
        self.assertEqual(mp["manutencao"]["tipo_intervalo"], "12_meses")
        fake._lancar_financeiro_pos_aprovacao.assert_called_once()
        self.assertEqual(
            fake._lancar_financeiro_pos_aprovacao.call_args.kwargs["cursor"] is not None,
            True,
        )
        conn = sqlite3.connect(self.path)
        try:
            status = conn.execute(
                "SELECT status FROM orcamentos_aguardo WHERE id=501"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(status, "APROVADO")

    def test_dialogo_cancelado_aborta_sem_salvar(self):
        fake = self._fake(None)
        fake.salvar_documento = Mock(return_value={"status": "APROVADO"})
        self._rodar_aprovacao(fake)
        fake.salvar_documento.assert_not_called()


class TestReabrir(unittest.TestCase):
    def _fake(self):
        fake = object.__new__(tela_os.FrmOS)
        fake.num_oc = 0
        fake.carregadas = []
        fake.carregar_dados_orcamento = lambda os_id: fake.carregadas.append(os_id)
        fake._atualizar_rotulo_botao_salvar = lambda: None
        return fake

    def _rodar(self, fake, status):
        with patch.object(
            tela_os.simpledialog, "askstring", return_value="501"
        ), patch.object(
            os_repository, "obter_status_os", return_value=status
        ), patch.object(
            tela_os.messagebox, "askyesno", return_value=True
        ), patch.object(
            tela_os.messagebox, "showinfo"
        ), patch.object(tela_os.messagebox, "showerror") as erro:
            tela_os.FrmOS.reabrir_os(fake)
        return erro

    def test_reabre_aprovado_preservando_identificador(self):
        fake = self._fake()
        self._rodar(fake, "APROVADO")
        self.assertEqual(fake.num_oc, 501)
        self.assertEqual(fake.carregadas, [501])
        self.assertTrue(fake._reabertura_em_andamento)

    def test_excluido_nao_reabre(self):
        fake = self._fake()
        erro = self._rodar(fake, "EXCLUIDO")
        self.assertEqual(fake.carregadas, [])
        self.assertIn("EXCLUIDA", str(erro.call_args))

    def test_inexistente_nao_reabre(self):
        fake = self._fake()
        erro = self._rodar(fake, None)
        self.assertEqual(fake.carregadas, [])
        self.assertIn("não encontrada", str(erro.call_args))


class TestFreteGuardasEBotoes(unittest.TestCase):
    def _estado(self, envios):
        return {
            "os_id": 501,
            "os": {"cliente": "Cliente Teste"},
            "cliente_endereco": "Rua Exemplo, 1",
            "equipamentos": [{"equipamento": "AKITA 2", "equipamento_id": "equip-0"}],
            "envios": envios,
            "operacoes": [],
            "arquivada": False,
            "logistica_revision": "",
        }

    def _fake(self, em_edicao, mostrar):
        fake = object.__new__(tela_os.FrmOS)
        fake.num_oc = 501
        fake.master = SimpleNamespace(role="ADMIN", usuario="tester")
        fake._logistica_os_em_andamento = False
        fake._orcamento_em_edicao = em_edicao
        fake.os_equipamentos = [{"equipamento": "AKITA 2"}]
        fake.indice_equipamento_ativo = 0
        fake._mostrar_envio_logistica_os = mostrar
        return fake

    def test_sem_salvar_avisa_e_nao_cota(self):
        import core.logistica.os_integration as integracao

        fake = self._fake(False, Mock())
        with patch.object(
            integracao, "obter_estado_logistica_os", return_value=self._estado([])
        ) as obter, patch.object(
            integracao, "cotar_fretes_os"
        ) as cotar, patch.object(
            tela_os.messagebox, "showwarning"
        ) as aviso:
            tela_os.FrmOS._abrir_frete_os(fake)
        aviso.assert_called_once()
        cotar.assert_not_called()
        self.assertTrue(obter.call_args.kwargs.get("somente_visual"))

    def test_envio_existente_delega_sem_nova_cotacao(self):
        import core.logistica.os_integration as integracao

        mostrar = Mock()
        fake = self._fake(True, mostrar)
        with patch.object(
            integracao,
            "obter_estado_logistica_os",
            return_value=self._estado([{"id": 7}]),
        ), patch.object(integracao, "cotar_fretes_os") as cotar:
            tela_os.FrmOS._abrir_frete_os(fake)
        mostrar.assert_called_once()
        cotar.assert_not_called()

    def test_botoes_na_sidebar(self):
        fonte_init = inspect.getsource(tela_os.FrmOS.__init__)
        i_reprovar = fonte_init.index("btn_reprovar")
        i_reabrir = fonte_init.index("btn_reabrir_os")
        i_produtos = fonte_init.index("btn_produtos")
        i_frete = fonte_init.index("btn_frete_os")
        self.assertLess(i_reprovar, i_reabrir)
        self.assertLess(i_reabrir, i_produtos)
        self.assertLess(i_produtos, i_frete)
        self.assertIn("command=self.reabrir_os", fonte_init)
        self.assertIn("command=self._abrir_logistica_compartilhada", fonte_init)
        self.assertNotIn("command=self._abrir_frete_os", fonte_init)


HTML_MARURI_CARRETILHA = """
<html><body>
<a href="/produto/pecas-carretilha-akita-2">AKITA 2</a>
<a href="/produto/pecas-carretilha-akita-2">AKITA 2 duplicado</a>
<a href="/contato">Contato</a>
</body></html>
"""

HTML_MARURI_MANUTENCAO = """
<html><body>
<a href="/produto/pecas-mol-sumax-akita">SUMAX AKITA</a>
</body></html>
"""

HTML_ALBATROZ = """
<html><body>
<a href="/produto/carretilha-akita-2/">Carretilha Akita 2</a>
<a href="/produto/molinete-sumax-akita/">Molinete Sumax Akita</a>
<a href="/categoria-produtos/carretilhas/">Categoria</a>
</body></html>
"""


class TestBuscaVistaDinamica(unittest.TestCase):
    def setUp(self):
        fontes.limpar_cache_fontes()
        for nome in ("_MARURI_CATALOGO_CACHE", "_ALBATROZ_CATALOGO_CACHE"):
            cache = getattr(fontes, nome, None)
            if isinstance(cache, dict):
                cache.clear()

    def test_maruri_busca_por_fixture(self):
        def _fetcher(url):
            if "pecas-carretilha" in url:
                return HTML_MARURI_CARRETILHA
            return HTML_MARURI_MANUTENCAO

        resultados = fontes.maruri_buscar_no_catalogo("AKITA 2", _fetcher)
        self.assertTrue(any("AKITA" in p["nome"].upper() for p in resultados))
        urls = [p["url"] for p in resultados]
        self.assertEqual(len(urls), len(set(urls)))

    def test_maruri_falha_de_rede_nao_propaga_na_tela(self):
        def _falha(url):
            raise OSError("rede indisponível")

        fake = object.__new__(tela_os.FrmOS)
        fake._buscar_pagina_tecnica = lambda url, timeout=None: (_ for _ in ()).throw(
            OSError("rede indisponível")
        )
        self.assertEqual(fake._maruri_buscar_catalogo("AKITA 2"), [])

    def test_albatroz_busca_por_fixture(self):
        resultados, status = fontes.albatroz_buscar_no_catalogo(
            "AKITA 2", lambda url: HTML_ALBATROZ, timeout_total=5.0
        )
        self.assertTrue(any("AKITA" in p["nome"].upper() for p in resultados))
        self.assertIsInstance(status, list)

    def test_albatroz_falha_de_rede_retorna_vazio(self):
        def _falha(url):
            raise OSError("rede indisponível")

        resultados, status = fontes.albatroz_buscar_no_catalogo(
            "AKITA 2", _falha, timeout_total=5.0
        )
        self.assertEqual(resultados, [])
        self.assertTrue(status)

    def test_tela_formata_candidatos_maruri_e_albatroz(self):
        fake = object.__new__(tela_os.FrmOS)
        fake._buscar_pagina_tecnica = lambda url, timeout=None: ("<html></html>", "text/html")
        with patch.object(
            fontes,
            "maruri_buscar_no_catalogo",
            return_value=[
                {
                    "nome": "AKITA 2",
                    "url": "https://marurifishing.com.py/produto/pecas-carretilha-akita-2/",
                    "tipo": "carretilha",
                    "categoria_origem": "pecas-carretilha",
                }
            ],
        ):
            cand = fake._maruri_buscar_catalogo("AKITA 2")
        self.assertEqual(cand[0]["tipo_documento"], "pagina_produto")
        self.assertEqual(cand[0]["maruri_tipo"], "carretilha")

        with patch.object(
            fontes,
            "albatroz_buscar_no_catalogo",
            return_value=(
                [
                    {
                        "nome": "AKITA 2",
                        "url": "https://www.albatrozfishing.com.br/produto/carretilha-akita-2/",
                        "tipo": "carretilha",
                        "categoria_origem": "carretilha_for_seven",
                    }
                ],
                ["ok"],
            ),
        ):
            cand, _status = fake._albatroz_buscar_catalogo("AKITA 2")
        self.assertEqual(cand[0]["albatroz_tipo"], "carretilha")
        self.assertEqual(cand[0]["fabricante"], "ALBATROZ")


class TestMigracaoMP(unittest.TestCase):
    def test_login_chama_migracao_depois_de_inicializar_banco(self):
        texto = Path(__file__).resolve().parent.parent.joinpath("login.py").read_text(
            encoding="utf-8"
        )
        pos_init = texto.index("def _inicializar_fluxo_pos_termos")
        trecho = texto[pos_init : pos_init + 3000]
        self.assertLess(
            trecho.index("inicializar_banco()"),
            trecho.index("migrar_manutencao_preventiva_bases_antigas()"),
        )

    def test_migracao_e_idempotente(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / "mp.db")
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE orcamentos_aguardo (id INTEGER PRIMARY KEY, status TEXT, "
            "data_finalizacao TEXT, manutencao_preventiva TEXT, dados_adicionais TEXT)"
        )
        conn.execute("CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)")
        mp = {
            "aprovacao": {"data_hora": "2026-11-01 10:00:00", "canal": "whatsapp"},
            "manutencao": {},
        }
        conn.execute(
            "INSERT INTO orcamentos_aguardo VALUES (501, 'APROVADO', NULL, ?, '{}')",
            (json.dumps(mp),),
        )
        conn.commit()
        conn.close()

        with patch.object(os_repository, "get_db_connection", _ConnectionFactory(path)):
            r1 = os_repository.migrar_manutencao_preventiva_bases_antigas()
            r2 = os_repository.migrar_manutencao_preventiva_bases_antigas()
        self.assertEqual(r1["processados"], 1)
        self.assertEqual(r2["motivo"], "ja_executado")
        self.assertEqual(r2["processados"], 0)

        conn = sqlite3.connect(path)
        try:
            gravado = json.loads(
                conn.execute(
                    "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id=501"
                ).fetchone()[0]
            )
        finally:
            conn.close()
        self.assertEqual(gravado["manutencao"]["tipo_intervalo"], "6_meses")


class TestResumoFormulario(unittest.TestCase):
    def test_atualiza_recebido_e_saldo(self):
        fake = object.__new__(tela_os.FrmOS)
        fake.num_oc = 501
        fake._total_os_atual = lambda: 200.0
        fake.lbl_recebido_form = _Label()
        fake.lbl_saldo_form = _Label()
        with patch.object(
            tela_os, "calcular_saldo_pendente_por_recebimentos", return_value=50.0
        ):
            fake._atualizar_resumo_recebimentos_form()
        self.assertIn("150", fake.lbl_recebido_form.text)
        self.assertIn("50", fake.lbl_saldo_form.text)


if __name__ == "__main__":
    unittest.main()
