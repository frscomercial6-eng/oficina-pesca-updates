# -*- coding: utf-8 -*-
"""Testes 6I (complemento): devolucao fisica de O.S. REPROVADO pelo cliente."""

import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
import zlib
from contextlib import contextmanager
from datetime import datetime
from importlib import import_module
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

import config
import util_recibo


SCHEMA = """
CREATE TABLE fluxo_caixa (
    id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
    tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
);
CREATE TABLE orcamentos_aguardo (
    id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
    equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
    valor_total REAL, sinal REAL, saldo REAL, status TEXT, data TEXT,
    itens_detalhes TEXT, dados_adicionais TEXT, status_entrega TEXT,
    data_finalizacao TEXT, data_entrega TEXT, manutencao_preventiva TEXT
);
CREATE TABLE historico_os (
    id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER, status_anterior TEXT,
    status_novo TEXT, acao TEXT, usuario TEXT, data_hora TEXT,
    detalhes TEXT, dados_adicionais TEXT, manutencao_preventiva TEXT,
    documento_tipo TEXT
);
CREATE TABLE dados_oficina (
    id INTEGER PRIMARY KEY, nome_oficina TEXT, endereco_oficina TEXT,
    telefone_oficina TEXT
);
INSERT INTO dados_oficina VALUES (1, 'Oficina Teste', 'Rua do Porto, 10', '11999990000');
"""


class FakeTabRecibos:
    def __init__(self):
        self.inseridos = []
        self.tags_configuradas = {}

    def get_children(self):
        return []

    def delete(self, *_args):
        return None

    def insert(self, *_args, **kwargs):
        item_id = f"I{len(self.inseridos) + 1}"
        self.inseridos.append((item_id, kwargs))
        return item_id

    def tag_configure(self, nome, **kwargs):
        self.tags_configuradas[nome] = kwargs


class BaseDevolucao6I(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.menu_import_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.menu_import_dir.cleanup)
        if "menu" not in sys.modules:
            caminho_teste = str(Path(cls.menu_import_dir.name) / "menu_import.db")
            with patch.object(config, "CAMINHO_BANCO", caminho_teste):
                import_module("menu")
        cls.menu = sys.modules["menu"]

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(SCHEMA)
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.addCleanup(self.conn.close)

    @contextmanager
    def conexao_teste(self):
        try:
            yield self.conn
        except Exception:
            self.conn.rollback()
            raise

    def _seed_reprovada(self, os_id=21, status="REPROVADO", status_entrega=""):
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, equipamento, defeito, valor_total, sinal, saldo,
                 itens_detalhes, data, status, status_entrega, data_entrega,
                 data_finalizacao)
            VALUES (?, 'Cliente Teste', 'Carretilha Teste', 'Revisao completa',
                    350, 150, 200, '[["Rolamento",2]]', '03/11/2026',
                    ?, ?, '', '')
            """,
            (os_id, status, status_entrega),
        )
        self.conn.execute(
            """
            INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
            VALUES ('03/11/2026', ?, 'ENTRADA', 50, 'ORDEM DE SERVICO', 'PIX')
            """,
            (f"SINAL O.S. {os_id} - Cliente Teste [APROVACAO] [PIX]",),
        )
        self.conn.execute(
            """
            INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
            VALUES ('03/11/2026', ?, 'ENTRADA', 100, 'ORDEM DE SERVICO', 'CARTAO')
            """,
            (f"SINAL O.S. {os_id} - Cliente Teste [APROVACAO] [CARTAO]",),
        )
        self.conn.execute(
            """
            INSERT INTO historico_os (os_id, status_anterior, status_novo, acao,
                                      detalhes, data_hora)
            VALUES (?, 'APROVADO', 'REPROVADO', 'REPROVACAO',
                    'Orcamento reprovado pelo cliente', '2026-11-25 14:30:00')
            """,
            (os_id,),
        )
        self.conn.commit()

    def _linha(self, os_id):
        return self.conn.execute(
            "SELECT status, status_entrega, data_entrega FROM orcamentos_aguardo WHERE id=?",
            (os_id,),
        ).fetchone()

    def _contar(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()[0]

    def _registrar(self, os_id=21):
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste):
            return util_recibo.registrar_devolucao_reprovada((os_id,), usuario="TESTE")

    def _gerar_devolucao(self, os_id=21, nome="dev.pdf"):
        destino = os.path.join(self.tempdir.name, nome)
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste), patch.object(
            util_recibo, "enviar_arquivo_para_drive_usuario"
        ), patch.object(util_recibo.os, "startfile", create=True):
            util_recibo.gerar_recibo_devolucao((os_id,), destino)
        return destino

    def _texto_pdf(self, caminho):
        conteudo = Path(caminho).read_bytes()
        self.assertTrue(conteudo.startswith(b"%PDF-"))
        partes = []
        for stream in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", conteudo, re.DOTALL):
            try:
                partes.append(zlib.decompress(stream))
            except Exception:
                partes.append(stream)
        return b"\n".join(partes)


class TestListagemRecibos6I(BaseDevolucao6I):
    def _fake_tela(self):
        capturado = {"info": ""}
        fake = SimpleNamespace(
            _dados_por_item={},
            tab_recibos=FakeTabRecibos(),
            lbl_info_recibo=SimpleNamespace(
                configure=lambda **kw: capturado.update(kw)
            ),
        )
        fake.carregar = MethodType(self.menu.FrmBaixaRecibo.carregar_os_finalizadas, fake)
        return fake, capturado

    def test_reprovado_aparece_em_vermelho_e_finalizada_permanece(self):
        self._seed_reprovada(32, status="REPROVADO")
        self._seed_reprovada(35, status="REPROVADA")
        self._seed_reprovada(33, status="REPROVADO", status_entrega="DEVOLVIDA")
        self._seed_reprovada(31, status="FINALIZADO", status_entrega="PENDENTE")
        self._seed_reprovada(34, status="FINALIZADO", status_entrega="ENTREGUE")
        fake, capturado = self._fake_tela()
        with patch.object(self.menu, "get_db_connection", self.conexao_teste):
            fake.carregar()
        por_id = {}
        for _item, kwargs in fake.tab_recibos.inseridos:
            por_id[int(kwargs["values"][0])] = kwargs
        self.assertEqual(set(por_id), {31, 32, 35})
        self.assertEqual(por_id[32]["tags"], ("reprovado",))
        self.assertEqual(por_id[35]["tags"], ("reprovado",))
        self.assertEqual(por_id[31]["tags"], ())
        self.assertEqual(por_id[32]["values"][6], "REPROVADO")
        self.assertIn("3 O.S.", capturado.get("text", ""))


class TestDevolucaoUtil6I(BaseDevolucao6I):
    def test_registrar_preserva_status_sem_pagamento_e_idempotente(self):
        self._seed_reprovada(21)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM fluxo_caixa"), 2)
        self.assertTrue(self._registrar())
        status, status_entrega, data_entrega = self._linha(21)
        self.assertEqual(status, "REPROVADO")
        self.assertEqual(status_entrega, "DEVOLVIDA")
        self.assertEqual(data_entrega, datetime.now().strftime("%d/%m/%Y"))
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=21 AND acao='DEVOLUCAO_REPROVADA'"
            ),
            1,
        )
        self.assertEqual(self._contar("SELECT COUNT(*) FROM fluxo_caixa"), 2)
        # Segunda tentativa: sem duplicar historico nem pagamentos.
        self.assertFalse(self._registrar())
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=21 AND acao='DEVOLUCAO_REPROVADA'"
            ),
            1,
        )
        self.assertEqual(self._contar("SELECT COUNT(*) FROM fluxo_caixa"), 2)
        self.assertEqual(self._linha(21)[0], "REPROVADO")

    def test_registrar_em_finalizada_e_bloqueado(self):
        self._seed_reprovada(22, status="FINALIZADO", status_entrega="PENDENTE")
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste):
            with self.assertRaises(ValueError):
                util_recibo.registrar_devolucao_reprovada((22,))
        self.assertEqual(self._linha(22)[0], "FINALIZADO")

    def test_recibo_devolucao_completo_e_reimpressao_sem_duplicidade(self):
        self._seed_reprovada(21)
        self.assertTrue(self._registrar())
        texto = self._texto_pdf(self._gerar_devolucao())
        for esperado in (
            b"Cliente Teste",
            b"Carretilha Teste",
            b"N OS: 21",
            b"Data da Reprovacao: 25/11/2026",
            b"reprovado pelo cliente em 25/11/2026",
            b"e o equipamento esta sendo devolvido nas condicoes",
            b"em que foi entregue a oficina",
            b"Valor Total: R$ 350.00",
            b"Total Recebido: R$ 150.00",
            b"VIA OFICINA",
            b"VIA CLIENTE",
        ):
            self.assertIn(esperado, texto)
        self.assertNotIn(b"TERMO DE GARANTIA", texto)
        self.assertEqual(self._linha(21)[0], "REPROVADO")
        # Reimpressao somente leitura.
        self._texto_pdf(self._gerar_devolucao(nome="dev2.pdf"))
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=21 AND acao='DEVOLUCAO_REPROVADA'"
            ),
            1,
        )
        self.assertEqual(self._contar("SELECT COUNT(*) FROM fluxo_caixa"), 2)

    def test_gerar_recibo_sem_registrar_devolucao_e_bloqueado(self):
        self._seed_reprovada(21)
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste):
            with self.assertRaises(ValueError):
                util_recibo.gerar_recibo_devolucao(
                    (21,), os.path.join(self.tempdir.name, "cedo.pdf")
                )
        self.assertEqual(self._linha(21)[0], "REPROVADO")
        self.assertEqual(self._linha(21)[1], "")

    def test_falha_pdf_preserva_devolucao_registrada(self):
        self._seed_reprovada(21)
        self.assertTrue(self._registrar())
        destino_invalido = os.path.join(self.tempdir.name, "pasta_inexistente", "dev.pdf")
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste), patch.object(
            util_recibo, "enviar_arquivo_para_drive_usuario"
        ), patch.object(util_recibo.os, "startfile", create=True):
            with self.assertRaises(Exception):
                util_recibo.gerar_recibo_devolucao((21,), destino_invalido)
        self.assertEqual(self._linha(21), ("REPROVADO", "DEVOLVIDA", self._linha(21)[2]))


class TestMenuBranchDevolucao6I(BaseDevolucao6I):
    def test_selecionar_reprovada_registra_devolucao_sem_baixa_financeira(self):
        dados = (36, "Cliente Teste", "Carretilha Teste", "Revisao completa",
                 350, 150, 200, "REPROVADO", "01/11/2026")
        fake = SimpleNamespace(
            master=SimpleNamespace(usuario="TESTE"),
            _selecionar_os=lambda *_a, **_k: dados,
            _atualizar_apos_entrega=Mock(),
            _perguntar_pagamentos=Mock(side_effect=AssertionError("nao deve perguntar pagamento")),
        )
        fake._registrar_devolucao_selecionada = MethodType(
            self.menu.FrmBaixaRecibo._registrar_devolucao_selecionada, fake
        )
        fake.gerar_recibo_selecionado = MethodType(
            self.menu.FrmBaixaRecibo.gerar_recibo_selecionado, fake
        )
        with patch.object(self.menu, "registrar_devolucao_reprovada", return_value=True) as mock_reg, patch.object(
            self.menu, "salvar_recibo_devolucao_com_dialogo", return_value="/tmp/dev.pdf"
        ), patch.object(
            self.menu, "concluir_entrega_os"
        ) as mock_concluir, patch.object(
            self.menu.messagebox, "askyesno", return_value=True
        ), patch.object(
            self.menu.messagebox, "showinfo"
        ) as mock_info, patch.object(
            self.menu.messagebox, "showerror"
        ) as mock_erro:
            fake.gerar_recibo_selecionado()
        mock_reg.assert_called_once()
        mock_concluir.assert_not_called()
        fake._perguntar_pagamentos.assert_not_called()
        mock_info.assert_called_once()
        mock_erro.assert_not_called()


if __name__ == "__main__":
    unittest.main()
