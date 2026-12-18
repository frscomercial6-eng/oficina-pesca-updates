# -*- coding: utf-8 -*-
"""Testes 6C: recebimento parcial manual na O.S. pelo caminho real de salvamento."""

import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

import tela_os
from core import os_service


class TestRecebimentoParcial6C(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.conn = sqlite3.connect(
            str(Path(self.tempdir.name) / "os6c.db"), isolation_level=None
        )
        self.addCleanup(self.conn.close)
        self.conn.executescript(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
                valor_total REAL, sinal REAL, saldo REAL, status TEXT, data TEXT,
                itens_detalhes TEXT, dados_adicionais TEXT,
                status_entrega TEXT DEFAULT 'PENDENTE',
                data_entrega TEXT, data_finalizacao TEXT, manutencao_preventiva TEXT
            );
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
            );
            CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);
            """
        )
        for os_id in (701, 702, 703):
            self.conn.execute(
                "INSERT INTO orcamentos_aguardo"
                " (id, cliente, valor_total, sinal, saldo, status, status_entrega)"
                " VALUES (?, 'CLIENTE 6C', 350, 0, 350, 'AGUARDANDO', 'PENDENTE')",
                (os_id,),
            )
        self.erros = []
        patcher_enviar = patch.object(
            os_service, "enviar_registro_os_central_silencioso", lambda *_a, **_k: None
        )
        patcher_enviar.start()
        self.addCleanup(patcher_enviar.stop)
        patcher_erro = patch.object(
            tela_os.messagebox,
            "showerror",
            lambda titulo, msg: self.erros.append((titulo, msg)),
        )
        patcher_erro.start()
        self.addCleanup(patcher_erro.stop)

    def _fake(self, os_id):
        fake = SimpleNamespace(
            num_oc=os_id,
            var_pagamento=SimpleNamespace(get=lambda: "50%_sinal", set=lambda _v: None),
            os_equipamentos=[
                {
                    "equipamento": "CARRETILHA TESTE",
                    "defeito": "REVISAO",
                    "itens": [["Servico", 1, "1", "350.00", "ATIVO"]],
                }
            ],
            txt_cliente=SimpleNamespace(get=lambda: "CLIENTE 6C"),
            txt_fone=SimpleNamespace(get=lambda: ""),
            txt_end_cliente=SimpleNamespace(get=lambda: ""),
            _salvar_equipamento_ativo=lambda: None,
            _normalizar_telefone_whatsapp=lambda t: t or "",
            atualizar_identificacao_documento=lambda _s: None,
            on_save_callback=None,
            _reabertura_em_andamento=False,
        )
        fake._normalizar_forma_pagamento = MethodType(
            tela_os.FrmOS._normalizar_forma_pagamento, fake
        )
        return fake

    def _salvar_com_cursor(self, os_id, pagamentos, sinal_efetivo, operation_id, reabertura=False):
        fake = self._fake(os_id)
        fake._reabertura_em_andamento = reabertura
        cursor = self.conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        dados = tela_os.FrmOS.salvar_documento(
            fake,
            status="APROVADO",
            forma_de_pagamento="manual",
            metodo_pagamento=(
                pagamentos[0][0] if len(pagamentos) == 1 else "MISTO"
            ),
            pagamentos_recebidos=pagamentos,
            sinal_efetivo=sinal_efetivo,
            operation_id=operation_id,
            cursor=cursor,
        )
        if dados is None:
            self.conn.rollback()
        else:
            self.conn.commit()
        return dados

    def _linha_os(self, os_id):
        return self.conn.execute(
            "SELECT sinal, saldo, status FROM orcamentos_aguardo WHERE id = ?",
            (os_id,),
        ).fetchone()

    def _fluxo(self):
        return self.conn.execute(
            "SELECT descricao, valor, metodo_pagamento FROM fluxo_caixa ORDER BY id"
        ).fetchall()

    def test_parcial_pix_e_cartao_150_em_350(self):
        dados = self._salvar_com_cursor(
            701, [("PIX", 50), ("CARTÃO", 100)], 150.0, "op-6c-parcial"
        )
        self.assertIsNotNone(dados, self.erros)
        self.assertEqual(self.erros, [])
        self.assertEqual(dados["sinal"], 150.0)
        self.assertEqual(dados["saldo"], 200.0)
        self.assertEqual(self._linha_os(701), (150.0, 200.0, "APROVADO"))
        linhas = self._fluxo()
        self.assertEqual(
            [(valor, metodo) for _desc, valor, metodo in linhas],
            [(50.0, "PIX"), (100.0, "CARTÃO")],
        )
        self.assertEqual(sum(valor for _d, valor, _m in linhas), 150.0)

    def test_segundo_recebimento_quita_sem_duplicar_anteriores(self):
        self.assertIsNotNone(
            self._salvar_com_cursor(
                701, [("PIX", 50), ("CARTÃO", 100)], 150.0, "op-6c-1"
            )
        )
        anteriores = self._fluxo()

        dados2 = self._salvar_com_cursor(
            701, [("PIX", 200)], 200.0, "op-6c-2"
        )
        self.assertIsNotNone(dados2, self.erros)
        self.assertEqual(self._linha_os(701), (350.0, 0.0, "APROVADO"))
        linhas = self._fluxo()
        self.assertEqual(linhas[:2], anteriores)
        self.assertEqual(len(linhas), 3)
        self.assertEqual(linhas[2][1:], (200.0, "PIX"))
        self.assertEqual(sum(valor for _d, valor, _m in linhas), 350.0)

    def test_reabertura_sem_duplicidade(self):
        self.assertIsNotNone(
            self._salvar_com_cursor(
                701, [("PIX", 50), ("CARTÃO", 100)], 150.0, "op-6c-1"
            )
        )
        # Reabrir a O.S. e reaprovando os mesmos valores nao duplica nada.
        dados = self._salvar_com_cursor(
            701,
            [("PIX", 50), ("CARTÃO", 100)],
            150.0,
            "op-6c-reabertura",
            reabertura=True,
        )
        self.assertIsNotNone(dados, self.erros)
        self.assertEqual(len(self._fluxo()), 2)
        self.assertEqual(self._linha_os(701), (150.0, 200.0, "APROVADO"))

    def test_replay_mesma_operation_nao_duplica(self):
        self.assertIsNotNone(
            self._salvar_com_cursor(
                701, [("PIX", 50), ("CARTÃO", 100)], 150.0, "op-6c-1"
            )
        )
        self.assertIsNotNone(
            self._salvar_com_cursor(
                701, [("PIX", 50), ("CARTÃO", 100)], 150.0, "op-6c-1"
            )
        )
        self.assertEqual(len(self._fluxo()), 2)
        self.assertEqual(self._linha_os(701), (150.0, 200.0, "APROVADO"))

    def test_rejeita_acima_do_saldo_e_preserva_anteriores(self):
        self.assertIsNotNone(
            self._salvar_com_cursor(
                701, [("PIX", 50), ("CARTÃO", 100)], 150.0, "op-6c-1"
            )
        )
        anteriores = self._fluxo()

        # Saldo disponivel = 200; receber 250 deve ser rejeitado.
        dados = self._salvar_com_cursor(
            701, [("PIX", 250)], 250.0, "op-6c-acima"
        )
        self.assertIsNone(dados)
        self.assertTrue(
            any("exceder" in msg for _titulo, msg in self.erros), self.erros
        )
        self.assertEqual(self._fluxo(), anteriores)
        self.assertEqual(self._linha_os(701), (150.0, 200.0, "APROVADO"))

    def test_sem_cursor_tambem_persiste_parcial(self):
        @contextmanager
        def conexao():
            yield self.conn

        fake = self._fake(701)
        with patch.object(tela_os, "get_db_connection", conexao):
            dados = tela_os.FrmOS.salvar_documento(
                fake,
                status="APROVADO",
                forma_de_pagamento="manual",
                metodo_pagamento="MISTO",
                pagamentos_recebidos=[("PIX", 50), ("CARTÃO", 100)],
                sinal_efetivo=150.0,
                operation_id="op-6c-sem-cursor",
            )
        self.assertIsNotNone(dados, self.erros)
        self.assertEqual(self._linha_os(701), (150.0, 200.0, "APROVADO"))
        self.assertEqual(len(self._fluxo()), 2)

    def test_formas_50_e_100_continuam_intactas(self):
        for os_id, forma, pagamento, esperado_sinal in (
            (702, "50%_sinal", [("PIX", 175)], 175.0),
            (703, "100%_total", [("PIX", 350)], 350.0),
        ):
            fake = self._fake(os_id)
            cursor = self.conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            dados = tela_os.FrmOS.salvar_documento(
                fake,
                status="APROVADO",
                forma_de_pagamento=forma,
                metodo_pagamento="PIX",
                pagamentos_recebidos=pagamento,
                operation_id=f"op-6c-{os_id}",
                cursor=cursor,
            )
            self.assertIsNotNone(dados, (forma, self.erros))
            self.conn.commit()
            self.assertEqual(
                self._linha_os(os_id),
                (esperado_sinal, 350.0 - esperado_sinal, "APROVADO"),
            )


if __name__ == "__main__":
    unittest.main()
