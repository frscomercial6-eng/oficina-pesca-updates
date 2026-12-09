# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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


class _CommitFailConnection:
    def __init__(self, conn, tracker=None):
        self.conn = conn
        self.tracker = tracker

    def cursor(self):
        return self.conn.cursor()

    def commit(self):
        raise RuntimeError("falha no commit")

    def rollback(self):
        if self.tracker is not None:
            self.tracker.append("rollback")
        self.conn.rollback()

    def close(self):
        self.conn.close()


class _CommitFailContext:
    def __init__(self, path: str, tracker=None):
        self.path = path
        self.tracker = tracker
        self.conn = None

    def __enter__(self):
        self.conn = sqlite3.connect(self.path)
        return _CommitFailConnection(self.conn, self.tracker)

    def __exit__(self, _exc_type, _exc, _tb):
        if self.conn is not None:
            self.conn.close()


class _TrackingConnection:
    def __init__(self, conn, tracker):
        self.conn = conn
        self.tracker = tracker

    def cursor(self):
        return self.conn.cursor()

    def commit(self):
        self.tracker["order"].append("commit")
        self.conn.commit()

    def rollback(self):
        self.tracker["order"].append("rollback")
        self.conn.rollback()

    def close(self):
        self.conn.close()


class _TrackingContext:
    def __init__(self, path: str, tracker):
        self.path = path
        self.tracker = tracker
        self.conn = None

    def __enter__(self):
        self.conn = sqlite3.connect(self.path)
        return _TrackingConnection(self.conn, self.tracker)

    def __exit__(self, _exc_type, _exc, _tb):
        if self.conn is not None:
            self.conn.close()


class TestTelaOSTransacao(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        conn = sqlite3.connect(self.path)
        conn.execute(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY,
                cliente TEXT,
                telefone_cliente_whatsapp TEXT,
                equipamento TEXT,
                defeito TEXT,
                resumo_equipamento_defeito TEXT,
                valor_total REAL,
                sinal REAL,
                saldo REAL,
                status TEXT,
                data TEXT,
                itens_detalhes TEXT,
                dados_adicionais TEXT,
                manutencao_preventiva TEXT,
                data_finalizacao TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                data TEXT,
                descricao TEXT,
                tipo TEXT,
                valor REAL,
                categoria TEXT,
                metodo_pagamento TEXT
            )
            """
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def _fake(self):
        return SimpleNamespace(
            num_oc=501,
            _reabertura_em_andamento=False,
            os_equipamentos=[],
            txt_equip=_Entry("Carretilha Shimano Curado 200"),
            txt_defeito=_Entry("Trava"),
            txt_cliente=_Entry("Cliente Teste"),
            txt_fone=_Entry("11999999999"),
            txt_end_cliente=_Entry("Rua X, 1"),
            ent_opcional=_Entry("0"),
            ent_frete=_Entry("0"),
            ent_desc=_Entry("0"),
            txt_prazo=_Entry("7 dias úteis"),
            txt_obs=_Entry(""),
            master=SimpleNamespace(usuario="tester"),
            on_save_callback=None,
            _salvar_equipamento_ativo=lambda: None,
            _coletar_itens_tabela=lambda: [],
            _parse_valor=lambda _valor: 0.0,
            _normalizar_telefone_whatsapp=lambda valor: valor,
            _coletar_itens_acompanhamento=lambda: {},
            atualizar_identificacao_documento=lambda _status: None,
            _auditar_salvar_entrada=lambda *_args, **_kwargs: None,
            _entrada_tem_equipamento=lambda: True,
            _salvando_documento=False,
            _orcamento_em_edicao=False,
            _alternar_estado_botao_salvar=lambda _salvando: None,
            _atualizar_lista_equipamentos_ui=lambda: None,
            atualizar_total=lambda: None,
            _restaurar_formulario_pos_salvamento=lambda: None,
            _atualizar_rotulo_botao_salvar=lambda: None,
        )

    def _fake_salvar_os_completa(self, os_id, cliente, telefone, _endereco, equipamentos, **kwargs):
        cursor = kwargs["cursor"]
        status = tela_os.normalizar_status_orcamento(kwargs.get("status", "AGUARDANDO"))
        equipamento = equipamentos[0] if equipamentos else {}
        cursor.execute(
            """
            INSERT INTO orcamentos_aguardo
            (id, cliente, telefone_cliente_whatsapp, equipamento, defeito, status, dados_adicionais)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(os_id),
                cliente,
                telefone,
                equipamento.get("equipamento", ""),
                equipamento.get("defeito", ""),
                status,
                "{}",
            ),
        )
        return {
            "status": status,
            "cliente": cliente,
            "telefone_cliente_whatsapp": telefone,
            "equipamento": equipamento.get("equipamento", ""),
            "defeito": equipamento.get("defeito", ""),
            "dados_adicionais": "{}",
            "manutencao_preventiva": kwargs.get("manutencao_preventiva"),
        }

    def _real_connection_factory(self, tracker):
        @contextmanager
        def factory():
            conn = sqlite3.connect(self.path)
            tracker["conn"] = conn
            try:
                yield conn
            finally:
                tracker["closed"] = True
                conn.close()

        return factory

    def _salvar(self, fake, status="AGUARDANDO", cursor=None, salvar=None, connection_factory=None):
        salvar = salvar or self._fake_salvar_os_completa
        connection_factory = connection_factory or _ConnectionFactory(self.path)
        with patch.object(tela_os, "get_db_connection", connection_factory), patch.object(
            tela_os, "salvar_os_completa", side_effect=salvar
        ), patch.object(tela_os, "criar_acompanhamento_os", return_value=None), patch.object(
            tela_os, "criar_ou_obter_acompanhamento_orcamento", return_value=None
        ), patch.object(tela_os.messagebox, "showerror"):
            return tela_os.FrmOS.salvar_documento(fake, status=status, cursor=cursor)

    def _salvar_entrada(self, fake, salvar=None, connection_factory=None):
        salvar = salvar or self._fake_salvar_os_completa
        connection_factory = connection_factory or _ConnectionFactory(self.path)
        original = tela_os.FrmOS.salvar_documento
        fake.salvar_documento = Mock(side_effect=lambda status: original(fake, status=status))
        with patch.object(tela_os, "get_db_connection", connection_factory), patch.object(
            tela_os, "salvar_os_completa", side_effect=salvar
        ), patch.object(tela_os, "criar_acompanhamento_os", return_value=None), patch.object(
            tela_os, "criar_ou_obter_acompanhamento_orcamento", return_value=None
        ), patch.object(tela_os.messagebox, "showerror"), patch.object(
            tela_os.messagebox, "showinfo"
        ):
            tela_os.FrmOS.salvar_entrada(fake)
        return fake.salvar_documento

    def _count(self):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute("SELECT COUNT(*) FROM orcamentos_aguardo").fetchone()[0]
        finally:
            conn.close()

    def test_entrada_preliminar_sem_cursor_e_persistida(self):
        fake = self._fake()
        dados = self._salvar(fake, status="AGUARDANDO")
        self.assertIsNotNone(dados)
        self.assertEqual(self._count(), 1)
        conn = sqlite3.connect(self.path)
        try:
            row = conn.execute(
                "SELECT cliente, equipamento, defeito, status FROM orcamentos_aguardo WHERE id=501"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], "CLIENTE TESTE")
        self.assertEqual(row[1], "CARRETILHA SHIMANO CURADO 200")
        self.assertEqual(row[2], "TRAVA")
        self.assertEqual(row[3], tela_os.STATUS_ORCAMENTO)
        self.assertNotEqual(row[3], "APROVADO")

    def test_entrada_preliminar_persiste_equipamento_sem_defeito(self):
        fake = self._fake()
        fake.txt_equip.value = "TESTE"
        fake.txt_defeito.value = ""

        dados = self._salvar(fake, status="AGUARDANDO")

        self.assertIsNotNone(dados)
        conn = sqlite3.connect(self.path)
        try:
            row = conn.execute(
                "SELECT equipamento, defeito FROM orcamentos_aguardo WHERE id=501"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], "TESTE")
        self.assertEqual(row[1], "")

    def _fake_reabertura(self, os_id=501):
        fake = self._fake()
        fake.num_oc = os_id
        fake.lbl_detalhes_aprovacao = SimpleNamespace(configure=lambda **_kwargs: None)
        fake.lbl_detalhes_manutencao = SimpleNamespace(configure=lambda **_kwargs: None)
        fake.lbl_detalhes_pagamento = SimpleNamespace(configure=lambda **_kwargs: None)
        fake.lbl_detalhes_observacoes = SimpleNamespace(configure=lambda **_kwargs: None)
        fake._data_aprovacao = None
        fake._intervalo_meses = None
        fake._pagamentos_fluxo = []
        fake._obs_cliente = ""
        fake._obs_equipamentos = []
        fake._restaurar_itens_acompanhamento = lambda _itens: None
        fake._atualizar_label_historico_itens = lambda: None
        fake._atualizar_lista_equipamentos_ui = lambda: None
        fake._limpar_formulario_item_ativo = lambda: None
        fake._aplicar_itens_tabela = lambda _itens: None
        fake._carregar_equipamento_no_form = lambda indice: tela_os.FrmOS._carregar_equipamento_no_form(fake, indice)
        fake._normalizar_forma_pagamento = lambda _valor: "pix"
        fake.var_pagamento = SimpleNamespace(set=lambda _valor: None)
        fake._atualizar_rotulo_botao_salvar = lambda: None
        fake.atualizar_total = lambda: None
        return fake

    def _reabrir(self, fake, os_id):
        with patch.object(tela_os, "get_db_connection", _ConnectionFactory(self.path)), patch.object(
            tela_os.messagebox, "showerror"
        ) as showerror:
            tela_os.FrmOS.carregar_dados_orcamento(fake, os_id)
        showerror.assert_not_called()

    def test_reabertura_preenche_equipamento_salvo(self):
        fake = self._fake()
        fake.txt_equip.value = "TESTE"
        fake.txt_defeito.value = ""
        self._salvar(fake, status="AGUARDANDO")

        reabertura = self._fake_reabertura()
        self._reabrir(reabertura, 501)

        self.assertEqual(reabertura.txt_equip.get(), "TESTE")
        self.assertEqual(reabertura.os_equipamentos[0]["equipamento"], "TESTE")

    def test_reabertura_nao_mistura_equipamentos(self):
        fake1 = self._fake()
        fake1.num_oc = 501
        fake1.txt_equip.value = "TESTE"
        fake1.txt_defeito.value = ""
        self._salvar(fake1, status="AGUARDANDO")

        fake2 = self._fake()
        fake2.num_oc = 502
        fake2.txt_equip.value = "TESTE 2"
        fake2.txt_defeito.value = ""
        self._salvar(fake2, status="AGUARDANDO")

        reabertura = self._fake_reabertura(502)
        self._reabrir(reabertura, 502)

        self.assertEqual(reabertura.txt_equip.get(), "TESTE 2")
        self.assertNotEqual(reabertura.txt_equip.get(), "TESTE")

    def test_salvar_entrada_usa_status_aguardando_orcamento(self):
        fake = self._fake()
        salvar = self._salvar_entrada(fake)
        salvar.assert_called_once_with(status=tela_os.STATUS_AGUARDANDO_ORCAMENTO)

    def test_salvar_entrada_persiste_no_card_aguardando_orcamento(self):
        fake = self._fake()
        self._salvar_entrada(fake)
        conn = sqlite3.connect(self.path)
        try:
            status = conn.execute(
                "SELECT status FROM orcamentos_aguardo WHERE id=501"
            ).fetchone()[0]
            aguardando = conn.execute(
                "SELECT COUNT(*) FROM orcamentos_aguardo "
                "WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO ORÇAMENTO'"
            ).fetchone()[0]
            orcamentos = conn.execute(
                "SELECT COUNT(*) FROM orcamentos_aguardo "
                "WHERE UPPER(COALESCE(status,'')) = 'ORÇAMENTO'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(status, tela_os.STATUS_AGUARDANDO_ORCAMENTO)
        self.assertNotEqual(status, "APROVADO")
        self.assertEqual(aguardando, 1)
        self.assertEqual(orcamentos, 0)

    def test_salvar_entrada_com_contextmanager_real(self):
        tracker = {}
        fake = self._fake()
        self._salvar_entrada(
            fake,
            connection_factory=self._real_connection_factory(tracker),
        )
        self.assertTrue(tracker["closed"])
        conn = sqlite3.connect(self.path)
        try:
            status = conn.execute(
                "SELECT status FROM orcamentos_aguardo WHERE id=501"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(status, tela_os.STATUS_AGUARDANDO_ORCAMENTO)

    def test_salvar_entrada_atualiza_dashboard_apos_commit(self):
        tracker = {}
        fake = self._fake()

        def salvar(*args, **kwargs):
            self.assertIsNone(kwargs.get("on_save_callback"))
            conn = sqlite3.connect(self.path)
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM orcamentos_aguardo "
                    "WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO ORÇAMENTO'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 0)
            return self._fake_salvar_os_completa(*args, **kwargs)

        def callback():
            conn = sqlite3.connect(self.path)
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM orcamentos_aguardo "
                    "WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO ORÇAMENTO'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 1)
            tracker["count"] = count

        fake.on_save_callback = callback
        self._salvar_entrada(fake, salvar=salvar)
        self.assertEqual(tracker["count"], 1)

    def test_callback_nao_e_executado_antes_do_commit(self):
        order = []
        fake = self._fake()

        def salvar(*args, **kwargs):
            order.append("service")
            self.assertIsNone(kwargs.get("on_save_callback"))
            return self._fake_salvar_os_completa(*args, **kwargs)

        def callback():
            order.append("callback")

        fake.on_save_callback = callback
        self._salvar_entrada(fake, salvar=salvar)
        self.assertEqual(order, ["service", "callback"])

    def test_falha_no_commit_nao_atualiza_dashboard(self):
        fake = self._fake()
        callback = Mock()
        fake.on_save_callback = callback
        dados = self._salvar(
            fake,
            connection_factory=lambda: _CommitFailContext(self.path),
        )
        self.assertIsNone(dados)
        callback.assert_not_called()
        self.assertEqual(self._count(), 0)

    def test_cursor_externo_nao_atualiza_antes_do_commit_do_chamador(self):
        fake = self._fake()
        callback = Mock()
        fake.on_save_callback = callback

        def salvar(*args, **kwargs):
            self.assertIsNone(kwargs.get("on_save_callback"))
            return self._fake_salvar_os_completa(*args, **kwargs)

        conn = sqlite3.connect(self.path)
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        try:
            dados = self._salvar(fake, status="AGUARDANDO", cursor=cursor, salvar=salvar)
            self.assertIsNotNone(dados)
            callback.assert_not_called()
            self.assertEqual(self._count(), 0)
            cursor.execute("SELECT COUNT(*) FROM orcamentos_aguardo")
            self.assertEqual(cursor.fetchone()[0], 1)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self._count(), 1)

    def test_entrada_os_e_pdv_aparecem_no_mesmo_card(self):
        fake = self._fake()
        self._salvar_entrada(fake)
        conn = sqlite3.connect(self.path)
        try:
            cursor = conn.cursor()
            self._fake_salvar_os_completa(
                502,
                "CLIENTE PDV",
                "11988887777",
                "Rua Y, 2",
                [{"equipamento": "MOTOR", "defeito": "NAO LIGA"}],
                status="AGUARDANDO ORÇAMENTO",
                cursor=cursor,
            )
            conn.commit()
            aguardando = conn.execute(
                "SELECT COUNT(*) FROM orcamentos_aguardo "
                "WHERE UPPER(COALESCE(status,'')) = 'AGUARDANDO ORÇAMENTO'"
            ).fetchone()[0]
            orcamentos = conn.execute(
                "SELECT COUNT(*) FROM orcamentos_aguardo "
                "WHERE UPPER(COALESCE(status,'')) = 'ORÇAMENTO'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(aguardando, 2)
        self.assertEqual(orcamentos, 0)

    def test_salvar_documento_sem_cursor_mantem_conexao_aberta(self):
        tracker = {}
        fake = self._fake()

        def salvar(*args, **kwargs):
            self.assertFalse(tracker.get("closed", False))
            tracker["conn"].execute("SELECT 1")
            return self._fake_salvar_os_completa(*args, **kwargs)

        dados = self._salvar(
            fake,
            salvar=salvar,
            connection_factory=self._real_connection_factory(tracker),
        )
        self.assertIsNotNone(dados)
        self.assertTrue(tracker["closed"])
        self.assertEqual(self._count(), 1)

    def test_falha_com_contextmanager_real_faz_rollback_e_fecha(self):
        tracker = {}
        fake = self._fake()

        def salvar_com_falha(*args, **kwargs):
            self._fake_salvar_os_completa(*args, **kwargs)
            raise RuntimeError("falha controlada")

        dados = self._salvar(
            fake,
            salvar=salvar_com_falha,
            connection_factory=self._real_connection_factory(tracker),
        )
        self.assertIsNone(dados)
        self.assertTrue(tracker["closed"])
        self.assertEqual(self._count(), 0)

    def test_falha_durante_salvamento_faz_rollback(self):
        fake = self._fake()

        def salvar_com_falha(*args, **kwargs):
            self._fake_salvar_os_completa(*args, **kwargs)
            raise RuntimeError("falha controlada")

        dados = self._salvar(fake, status="AGUARDANDO", salvar=salvar_com_falha)
        self.assertIsNone(dados)
        self.assertEqual(self._count(), 0)

    def test_cursor_externo_nao_faz_commit_antecipado(self):
        fake = self._fake()
        conn = sqlite3.connect(self.path)
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        try:
            dados = self._salvar(fake, status="AGUARDANDO", cursor=cursor)
            self.assertIsNotNone(dados)
            self.assertEqual(self._count(), 0)
            cursor.execute("SELECT COUNT(*) FROM orcamentos_aguardo")
            self.assertEqual(cursor.fetchone()[0], 1)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self._count(), 1)

    def _fake_aprovacao(self):
        escolha = {"pagamentos": [("PIX", 100)], "operation_id": "op-1"}
        fake = SimpleNamespace(
            num_oc=501,
            _pagamento_aprovacao_pendente=None,
            master=SimpleNamespace(usuario="tester"),
            var_pagamento=SimpleNamespace(set=lambda _valor: None),
            _dialogo_confirmacao_aprovacao=lambda: {
                "canal": "whatsapp",
                "tipo_intervalo": "6_meses",
                "meses": 6,
            },
            _montar_manutencao_preventiva=lambda *_args, **_kwargs: {},
            _selecionar_pagamento_simples=lambda *_args, **_kwargs: escolha,
            _normalizar_forma_pagamento=lambda _valor: "pix",
            _ultimos_dados_salvos=None,
            gerar_documento_pdf=lambda *_args, **_kwargs: None,
            _lancar_financeiro_pos_aprovacao=lambda *_args, **_kwargs: None,
        )
        return fake

    def _aprovar(self, fake, historico=None, connection_factory=None):
        connection_factory = connection_factory or _ConnectionFactory(self.path)
        with patch.object(tela_os, "get_db_connection", connection_factory), patch.object(
            tela_os, "obter_status_anterior_os", return_value="AGUARDANDO"
        ), patch.object(
            tela_os, "calcular_saldo_pendente_por_recebimentos", return_value=100
        ), patch.object(
            tela_os, "encerrar_ciclo_orcamento", return_value=True
        ), patch.object(
            tela_os, "registrar_historico_os", side_effect=historico
        ), patch.object(tela_os.messagebox, "showerror"):
            tela_os.FrmOS.aprovar_os(fake, 100, "Cliente Teste")

    def test_aprovacao_mantem_transacao_propria_e_commit(self):
        fake = self._fake_aprovacao()

        def salvar_aprovado(**kwargs):
            cursor = kwargs["cursor"]
            cursor.execute(
                "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (?, ?, ?, ?)",
                (501, "CLIENTE TESTE", "APROVADO", "{}"),
            )
            return {
                "status": "APROVADO",
                "dados_adicionais": "{}",
                "manutencao_preventiva": {},
            }

        fake.salvar_documento = salvar_aprovado
        self._aprovar(fake)
        self.assertEqual(self._count(), 1)
        conn = sqlite3.connect(self.path)
        try:
            status = conn.execute("SELECT status FROM orcamentos_aguardo WHERE id=501").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(status, "APROVADO")

    def test_aprovacao_com_falha_faz_rollback_sem_parciais(self):
        fake = self._fake_aprovacao()
        callback = Mock()
        fake.on_save_callback = callback

        def salvar_aprovado(**kwargs):
            cursor = kwargs["cursor"]
            cursor.execute(
                "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (?, ?, ?, ?)",
                (501, "CLIENTE TESTE", "APROVADO", "{}"),
            )
            return {
                "status": "APROVADO",
                "dados_adicionais": "{}",
                "manutencao_preventiva": {},
            }

        fake.salvar_documento = salvar_aprovado
        self._aprovar(fake, historico=RuntimeError("falha no historico"))
        self.assertEqual(self._count(), 0)
        callback.assert_not_called()

    def test_aprovacao_cursor_externo_atualiza_dashboard_apos_commit(self):
        fake = self._fake_aprovacao()
        tracker = {}

        def salvar_aprovado(**kwargs):
            self.assertIsNone(kwargs.get("on_save_callback"))
            cursor = kwargs["cursor"]
            cursor.execute(
                "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (?, ?, ?, ?)",
                (501, "CLIENTE TESTE", "APROVADO", "{}"),
            )
            return {
                "status": "APROVADO",
                "dados_adicionais": "{}",
                "manutencao_preventiva": {},
            }

        def callback():
            conn = sqlite3.connect(self.path)
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM orcamentos_aguardo "
                    "WHERE UPPER(COALESCE(status,'')) = 'APROVADO'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 1)
            tracker["count"] = count

        fake.salvar_documento = salvar_aprovado
        fake.on_save_callback = callback
        self._aprovar(fake)
        self.assertEqual(tracker["count"], 1)

    def _fake_aprovacao_com_lancamento_real(self, forma="50%_sinal"):
        fake = self._fake_aprovacao()
        fake._normalizar_forma_pagamento = lambda _valor: forma
        fake._lancar_financeiro_pos_aprovacao = (
            lambda *args, **kwargs: tela_os.FrmOS._lancar_financeiro_pos_aprovacao(fake, *args, **kwargs)
        )
        return fake

    def _salvar_aprovado_substituindo(self, **kwargs):
        cursor = kwargs["cursor"]
        cursor.execute(
            "INSERT OR REPLACE INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (?, ?, ?, ?)",
            (501, "CLIENTE TESTE", "APROVADO", "{}"),
        )
        return {
            "status": "APROVADO",
            "dados_adicionais": "{}",
            "manutencao_preventiva": {},
        }

    def _contar_fluxo(self):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0]
        finally:
            conn.close()

    def test_aprovacao_lanca_financeiro_no_mesmo_commit(self):
        fake = self._fake_aprovacao_com_lancamento_real()
        callback = Mock()
        fake.on_save_callback = callback
        fake.salvar_documento = self._salvar_aprovado_substituindo
        self._aprovar(fake)
        self.assertEqual(self._count(), 1)
        conn = sqlite3.connect(self.path)
        try:
            rows = conn.execute(
                "SELECT descricao, valor, metodo_pagamento FROM fluxo_caixa"
            ).fetchall()
            guard = conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(rows, [("SINAL O.S. 501 - Cliente Teste (50% ENTRADA)", 50.0, "PIX")])
        self.assertEqual(guard, 1)
        callback.assert_called_once()

    def test_aprovacao_falha_financeira_faz_rollback_integral(self):
        conn = sqlite3.connect(self.path)
        try:
            conn.execute(
                """
                CREATE TRIGGER falhar_lancamento_teste BEFORE INSERT ON fluxo_caixa
                WHEN NEW.descricao LIKE '%(50% ENTRADA)%'
                BEGIN SELECT RAISE(ABORT, 'falha financeira injetada'); END
                """
            )
            conn.commit()
        finally:
            conn.close()
        fake = self._fake_aprovacao_com_lancamento_real()
        callback = Mock()
        fake.on_save_callback = callback
        fake.salvar_documento = self._salvar_aprovado_substituindo
        self._aprovar(fake)
        self.assertEqual(self._count(), 0)
        self.assertEqual(self._contar_fluxo(), 0)
        conn = sqlite3.connect(self.path)
        try:
            tabela = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operacoes_recebimento_os'"
            ).fetchone()
            if tabela:
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 0
                )
        finally:
            conn.close()
        callback.assert_not_called()

    def test_aprovacao_repetida_nao_duplica_lancamento(self):
        fake = self._fake_aprovacao_com_lancamento_real()
        fake.salvar_documento = self._salvar_aprovado_substituindo
        self._aprovar(fake)
        fake2 = self._fake_aprovacao_com_lancamento_real()
        fake2.salvar_documento = self._salvar_aprovado_substituindo
        self._aprovar(fake2)
        self.assertEqual(self._count(), 1)
        self.assertEqual(self._contar_fluxo(), 1)
        conn = sqlite3.connect(self.path)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 1
            )
        finally:
            conn.close()

    def test_aprovacao_100_entrega_nao_lanca_financeiro(self):
        fake = self._fake_aprovacao_com_lancamento_real(forma="100%_entrega")
        fake.salvar_documento = self._salvar_aprovado_substituindo
        self._aprovar(fake)
        self.assertEqual(self._count(), 1)
        conn = sqlite3.connect(self.path)
        try:
            status = conn.execute("SELECT status FROM orcamentos_aguardo WHERE id=501").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(status, "APROVADO")
        self.assertEqual(self._contar_fluxo(), 0)

    def test_lancamento_identificacao_exata_nao_confunde_os_123_com_1234(self):
        conn = sqlite3.connect(self.path)
        try:
            conn.execute(
                "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) "
                "VALUES ('09/12/2026', 'O.S. 1234 - Outro Cliente (100% TOTAL)', 'ENTRADA', 999, 'ORDEM DE SERVIÇO', 'PIX')"
            )
            conn.commit()
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            lancou = tela_os.FrmOS._lancar_financeiro_pos_aprovacao(
                SimpleNamespace(num_oc=123), 100, "Cliente", "100%_total", "PIX", cursor=cursor
            )
            conn.commit()
            self.assertTrue(lancou)
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            relancou = tela_os.FrmOS._lancar_financeiro_pos_aprovacao(
                SimpleNamespace(num_oc=123), 100, "Cliente", "100%_total", "PIX", cursor=cursor
            )
            conn.commit()
            self.assertFalse(relancou)
            rows = conn.execute(
                "SELECT descricao, valor FROM fluxo_caixa WHERE valor = 100"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("O.S. 123 - Cliente (100% TOTAL)", 100.0)])

    def test_lancamento_concorrente_mesmo_os_gera_um_lancamento(self):
        from concurrent.futures import ThreadPoolExecutor

        def lancar(_indice):
            conn = sqlite3.connect(self.path, timeout=10)
            try:
                cursor = conn.cursor()
                cursor.execute("BEGIN IMMEDIATE")
                lancou = tela_os.FrmOS._lancar_financeiro_pos_aprovacao(
                    SimpleNamespace(num_oc=501), 100, "Cliente Teste", "50%_sinal", "PIX", cursor=cursor
                )
                conn.commit()
                return lancou
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            resultados = list(executor.map(lancar, range(2)))
        self.assertEqual(sorted(resultados), [False, True])
        self.assertEqual(self._contar_fluxo(), 1)
        conn = sqlite3.connect(self.path)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 1
            )
        finally:
            conn.close()

    def test_aprovacao_falha_no_commit_faz_rollback_integral(self):
        fake = self._fake_aprovacao_com_lancamento_real()
        callback = Mock()
        fake.on_save_callback = callback
        fake.salvar_documento = self._salvar_aprovado_substituindo
        self._aprovar(fake, connection_factory=lambda: _CommitFailContext(self.path))
        self.assertEqual(self._count(), 0)
        self.assertEqual(self._contar_fluxo(), 0)
        conn = sqlite3.connect(self.path)
        try:
            tabela = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operacoes_recebimento_os'"
            ).fetchone()
            if tabela:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 0)
        finally:
            conn.close()
        callback.assert_not_called()

    def test_aprovacao_salvar_documento_none_aborta_sem_lancar(self):
        fake = self._fake_aprovacao_com_lancamento_real()
        callback = Mock()
        fake.on_save_callback = callback

        def salvar_none(**kwargs):
            kwargs["cursor"].execute(
                "INSERT OR REPLACE INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (?, ?, ?, ?)",
                (501, "CLIENTE TESTE", "APROVADO", "{}"),
            )
            return None

        fake.salvar_documento = salvar_none
        self._aprovar(fake)
        self.assertEqual(self._count(), 0)
        self.assertEqual(self._contar_fluxo(), 0)
        callback.assert_not_called()

    def test_lancamento_legado_sem_cursor_insere_e_nao_duplica(self):
        fake_os = SimpleNamespace(num_oc=501)
        with patch.object(tela_os, "get_db_connection", _ConnectionFactory(self.path)):
            lancou = tela_os.FrmOS._lancar_financeiro_pos_aprovacao(
                fake_os, 100, "Cliente Teste", "50%_sinal", "PIX"
            )
            relancou = tela_os.FrmOS._lancar_financeiro_pos_aprovacao(
                fake_os, 100, "Cliente Teste", "50%_sinal", "PIX"
            )
        self.assertTrue(lancou)
        self.assertFalse(relancou)
        self.assertEqual(self._contar_fluxo(), 1)
        conn = sqlite3.connect(self.path)
        try:
            rows = conn.execute(
                "SELECT descricao, valor, metodo_pagamento FROM fluxo_caixa"
            ).fetchall()
            guardas = conn.execute(
                "SELECT operation_id, os_id, valor_total_cents FROM operacoes_recebimento_os"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("SINAL O.S. 501 - Cliente Teste (50% ENTRADA)", 50.0, "PIX")])
        self.assertEqual(guardas, [("aprovacao-os-501-50%_sinal-5000-PIX", 501, 5000)])

    def test_lancamento_legado_sem_cursor_falha_faz_rollback(self):
        conn = sqlite3.connect(self.path)
        try:
            conn.execute(
                """
                CREATE TRIGGER falhar_legado_teste BEFORE INSERT ON fluxo_caixa
                WHEN NEW.descricao LIKE '%(50% ENTRADA)%'
                BEGIN SELECT RAISE(ABORT, 'falha legada injetada'); END
                """
            )
            conn.commit()
        finally:
            conn.close()
        fake_os = SimpleNamespace(num_oc=501)
        with patch.object(tela_os, "get_db_connection", _ConnectionFactory(self.path)):
            with self.assertRaises(sqlite3.IntegrityError):
                tela_os.FrmOS._lancar_financeiro_pos_aprovacao(
                    fake_os, 100, "Cliente Teste", "50%_sinal", "PIX"
                )
        self.assertEqual(self._contar_fluxo(), 0)
        conn = sqlite3.connect(self.path)
        try:
            tabela = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operacoes_recebimento_os'"
            ).fetchone()
            if tabela:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 0)
        finally:
            conn.close()

    def test_exclusao_manual_permite_reaprovacao_sem_duplicar(self):
        from core.financeiro import repository as financeiro_repository

        def fake_aprovando():
            fake = self._fake_aprovacao_com_lancamento_real()
            fake._selecionar_pagamento_simples = lambda *_a, **_k: {
                "pagamentos": [("PIX", 50)],
                "condicao": "50%_sinal",
                "metodo": "PIX",
            }
            fake.salvar_documento = self._salvar_aprovado_substituindo
            return fake

        self._aprovar(fake_aprovando())
        conn = sqlite3.connect(self.path)
        try:
            lancamento_id = conn.execute("SELECT id FROM fluxo_caixa").fetchone()[0]
            self.assertEqual(
                conn.execute("SELECT operation_id FROM operacoes_recebimento_os").fetchall(),
                [("aprovacao-os-501-50%_sinal-5000-PIX",)],
            )
        finally:
            conn.close()

        with patch.object(financeiro_repository, "get_db_connection", _ConnectionFactory(self.path)):
            financeiro_repository.excluir_lancamento_financeiro(lancamento_id, "tester")

        self.assertEqual(self._contar_fluxo(), 0)
        conn = sqlite3.connect(self.path)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM historico_exclusoes_fluxo_caixa").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 0
            )
        finally:
            conn.close()

        self._aprovar(fake_aprovando())
        self.assertEqual(self._count(), 1)
        self.assertEqual(self._contar_fluxo(), 1)
        conn = sqlite3.connect(self.path)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute(
                    "SELECT status FROM orcamentos_aguardo WHERE id=501"
                ).fetchone()[0],
                "APROVADO",
            )
        finally:
            conn.close()

    def _fake_reprovacao(self):
        return SimpleNamespace(
            num_oc=501,
            txt_cliente=_Entry("Cliente Teste"),
            txt_fone=_Entry("11999999999"),
            master=SimpleNamespace(usuario="tester"),
            on_save_callback=None,
            _normalizar_telefone_whatsapp=lambda valor: valor,
            atualizar_identificacao_documento=lambda _status: None,
            _gerar_pdf_orcamento_reprovado_automatico=lambda **_kwargs: None,
        )

    def _reprovar(self, fake, connection_factory, historico=None):
        with patch.object(tela_os.messagebox, "askyesno", return_value=True), patch.object(
            tela_os.messagebox, "showinfo"
        ), patch.object(tela_os, "obter_status_anterior_os", return_value="AGUARDANDO"), patch.object(
            tela_os, "get_db_connection", connection_factory
        ), patch.object(
            tela_os, "encerrar_ciclo_orcamento", return_value=None
        ), patch.object(
            tela_os, "criar_acompanhamento_os_a_partir_orcamento", return_value=None
        ), patch.object(
            tela_os, "registrar_historico_os", side_effect=historico
        ), patch.object(
            tela_os, "enviar_registro_os_central_silencioso", return_value=None
        ), patch.object(
            tela_os.logger, "exception"
        ):
            tela_os.FrmOS.clicar_reprovado(fake)

    def test_reprovacao_cursor_externo_callback_apos_commit(self):
        fake = self._fake_reprovacao()
        tracker = {"order": []}

        def salvar_reprovado(status, cursor):
            self.assertEqual(status, "REPROVADO")
            tracker["order"].append("service")
            cursor.execute(
                "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (?, ?, ?, ?)",
                (501, "CLIENTE TESTE", "REPROVADO", "{}"),
            )
            return {
                "status": "REPROVADO",
                "dados_adicionais": "{}",
                "manutencao_preventiva": {},
            }

        def historico(**_kwargs):
            tracker["order"].append("history")

        def callback():
            tracker["order"].append("callback")
            conn = sqlite3.connect(self.path)
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM orcamentos_aguardo "
                    "WHERE UPPER(COALESCE(status,'')) = 'REPROVADO'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 1)

        fake.salvar_documento = salvar_reprovado
        fake.on_save_callback = callback
        self._reprovar(
            fake,
            lambda: _TrackingContext(self.path, tracker),
            historico=historico,
        )
        self.assertEqual(tracker["order"], ["service", "history", "commit", "callback"])
        self.assertEqual(self._count(), 1)

    def test_reprovacao_commit_falha_nao_atualiza_dashboard(self):
        fake = self._fake_reprovacao()
        callback = Mock()
        fake.on_save_callback = callback
        tracker = []

        def salvar_reprovado(status, cursor):
            self.assertEqual(status, "REPROVADO")
            cursor.execute(
                "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (?, ?, ?, ?)",
                (501, "CLIENTE TESTE", "REPROVADO", "{}"),
            )
            return {
                "status": "REPROVADO",
                "dados_adicionais": "{}",
                "manutencao_preventiva": {},
            }

        fake.salvar_documento = salvar_reprovado
        with self.assertRaises(RuntimeError):
            self._reprovar(
                fake,
                lambda: _CommitFailContext(self.path, tracker),
                historico=lambda **_kwargs: None,
            )
        self.assertEqual(tracker, ["rollback"])
        callback.assert_not_called()
        self.assertEqual(self._count(), 0)


if __name__ == "__main__":
    unittest.main()