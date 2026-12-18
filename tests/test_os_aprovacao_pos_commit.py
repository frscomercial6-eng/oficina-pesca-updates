# -*- coding: utf-8 -*-
"""Regressao ERRNO 9 na aprovacao de O.S. (beta 1.0.68).

Evidencia da beta: a transacao commitou (O.S. APROVADO + historico +
fluxo de caixa) mas a etapa pos-commit (PDF) falhava no mesmo try e era
reportada como "Erro ao aprovar O.S.". Estes testes garantem:
- falha pos-commit (ex.: OSError 9 no PDF) NAO invalida a aprovacao;
- falha dentro da transacao faz rollback integral (nada parcial);
- repetir a aprovacao nao duplica o registro da O.S.
"""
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

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ.setdefault("OFP_DB_PATH", os.path.join(tempfile.mkdtemp(prefix="ofp_aprovacao_"), "oficina.db"))

import tela_os  # noqa: E402


class _Factory:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def __call__(self):
        conn = sqlite3.connect(self.path)
        try:
            yield conn
        finally:
            conn.close()


class TestAprovacaoPosCommit(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ofp_aprovacao_db_")
        self.path = os.path.join(self.dir, "oficina.db")
        conn = sqlite3.connect(self.path)
        conn.execute(
            "CREATE TABLE orcamentos_aguardo (id INTEGER PRIMARY KEY, cliente TEXT, status TEXT, dados_adicionais TEXT)"
        )
        conn.commit()
        conn.close()

    def _fake(self):
        escolha = {"condicao": "pix", "metodo": "PIX", "pagamentos": [("PIX", 100)], "operation_id": "op-1"}

        def salvar_aprovado(**kwargs):
            cursor = kwargs["cursor"]
            cursor.execute(
                "INSERT INTO orcamentos_aguardo (id, cliente, status, dados_adicionais) VALUES (501, 'CLIENTE TESTE', 'APROVADO', '{}') "
                "ON CONFLICT(id) DO UPDATE SET status='APROVADO'"
            )
            return {"status": "APROVADO", "dados_adicionais": "{}", "manutencao_preventiva": {}}

        fake = SimpleNamespace(
            num_oc=501,
            master=SimpleNamespace(usuario="tester"),
            var_pagamento=SimpleNamespace(set=lambda _v: None),
            _dialogo_confirmacao_aprovacao=lambda: {"canal": "whatsapp", "tipo_intervalo": "6_meses", "meses": 6},
            _montar_manutencao_preventiva=lambda *_a, **_k: {},
            _selecionar_pagamento_simples=lambda *_a, **_k: escolha,
            _normalizar_forma_pagamento=lambda _v: "pix",
            _ultimos_dados_salvos=None,
            salvar_documento=salvar_aprovado,
            _lancar_financeiro_pos_aprovacao=lambda *_a, **_k: True,
            gerar_documento_pdf=lambda *_a, **_k: None,
        )
        return fake

    def _aprovar(self, fake):
        showerror = Mock()
        showwarning = Mock()
        registrar = Mock(return_value=1)
        with patch.object(tela_os, "get_db_connection", _Factory(self.path)), patch.object(
            tela_os, "obter_status_anterior_os", return_value="AGUARDANDO"
        ), patch.object(
            tela_os, "calcular_saldo_pendente_por_recebimentos", return_value=100
        ), patch.object(
            tela_os, "registrar_historico_os", registrar
        ), patch.object(
            tela_os, "encerrar_ciclo_orcamento_service", return_value=True
        ), patch.object(
            tela_os, "reverter_acompanhamento_aprovacao_service", return_value=True
        ), patch.object(
            tela_os, "garantir_tabelas_acompanhamento", lambda _c: None
        ), patch.object(
            tela_os.messagebox, "showerror", showerror
        ), patch.object(
            tela_os.messagebox, "showwarning", showwarning
        ):
            tela_os.FrmOS.aprovar_os(fake, 100, "CLIENTE TESTE")
        return showerror, showwarning, registrar

    def _linhas_os(self):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute("SELECT id, status FROM orcamentos_aguardo ORDER BY id").fetchall()
        finally:
            conn.close()

    def test_falha_pos_commit_errno9_nao_invalida_aprovacao(self):
        fake = self._fake()

        def pdf_falha(*_a, **_k):
            raise OSError(9, "Bad file descriptor")

        fake.gerar_documento_pdf = pdf_falha
        showerror, showwarning, registrar = self._aprovar(fake)
        self.assertEqual(self._linhas_os(), [(501, "APROVADO")])
        self.assertEqual(registrar.call_count, 1)
        showerror.assert_not_called()
        self.assertEqual(showwarning.call_count, 1)

    def test_falha_na_transacao_faz_rollback_integral(self):
        fake = self._fake()

        def lancar_falha(*_a, **_k):
            raise RuntimeError("falha no financeiro")

        fake._lancar_financeiro_pos_aprovacao = lancar_falha
        showerror, showwarning, _registrar = self._aprovar(fake)
        self.assertEqual(self._linhas_os(), [])
        self.assertEqual(showerror.call_count, 1)
        showwarning.assert_not_called()

    def test_repetir_aprovacao_apos_falha_pos_commit_nao_duplica(self):
        fake = self._fake()

        def pdf_falha(*_a, **_k):
            raise OSError(9, "Bad file descriptor")

        fake.gerar_documento_pdf = pdf_falha
        self._aprovar(fake)
        fake.gerar_documento_pdf = lambda *_a, **_k: "doc.pdf"
        showerror, showwarning, _registrar = self._aprovar(fake)
        self.assertEqual(self._linhas_os(), [(501, "APROVADO")])
        showerror.assert_not_called()
        showwarning.assert_not_called()


if __name__ == "__main__":
    unittest.main()
