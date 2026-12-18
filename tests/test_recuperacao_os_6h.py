# -*- coding: utf-8 -*-
"""Testes 6H: auditoria de status + recibo de entrega e fechamento da O.S."""

import json
import os
import re
import sqlite3
import tempfile
import unittest
import zlib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

import tela_os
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


class TestStatusPreservados6H(unittest.TestCase):
    def _status_salvo(self, status_documento):
        capturado = {}
        fake = SimpleNamespace(
            _gerando_orcamento=False,
            status_documento=status_documento,
            tipo_documento="ORÇAMENTO",
            txt_cliente=SimpleNamespace(get=lambda *a, **k: "CLIENTE 6H"),
            txt_fone=SimpleNamespace(get=lambda *a, **k: "11988887777"),
        )
        fake.salvar_documento = lambda **kwargs: capturado.update(kwargs)
        fake.gerar_documento_pdf = lambda *a, **k: "/tmp/doc6h.pdf"
        fake._oferecer_envio_whatsapp = Mock()
        fake.finalizar_e_abrir_pdf = MethodType(
            tela_os.FrmOS.finalizar_e_abrir_pdf, fake
        )
        erros = []
        with patch.object(
            tela_os.messagebox, "showerror", lambda t, m, **_k: erros.append((t, m))
        ), patch.object(
            tela_os.messagebox, "showwarning", lambda t, m, **_k: erros.append((t, m))
        ):
            fake.finalizar_e_abrir_pdf()
        self.assertEqual(erros, [])
        return capturado.get("status")

    def test_cancelado_permanence_cancelado(self):
        self.assertEqual(self._status_salvo("CANCELADO"), "CANCELADO")

    def test_excluido_permanence_excluido(self):
        self.assertEqual(self._status_salvo("EXCLUIDO"), "EXCLUIDO")

    def test_reprovada_permanence_reprovada(self):
        self.assertEqual(self._status_salvo("REPROVADA"), "REPROVADA")

    def test_status_operacionais_preservados(self):
        for status in ("APROVADO", "EM ANDAMENTO", "FINALIZADO", "ENTREGUE", "REPROVADO"):
            with self.subTest(status=status):
                self.assertEqual(self._status_salvo(status), status)

    def test_aguardando_orcamento_preservado(self):
        self.assertEqual(
            self._status_salvo("AGUARDANDO ORÇAMENTO"), "AGUARDANDO ORÇAMENTO"
        )

    def test_status_desconhecido_nao_vira_aguardando(self):
        self.assertEqual(self._status_salvo("EM ANALISE"), "EM ANALISE")

    def test_status_com_espacos_e_minusculas_preservado(self):
        self.assertEqual(self._status_salvo(" cancelado "), "CANCELADO")

    def test_orcamento_novo_continua_aguardando(self):
        for status in ("", "AGUARDANDO", "ORÇAMENTO", "ORCAMENTO"):
            with self.subTest(status=status):
                self.assertEqual(self._status_salvo(status), "AGUARDANDO")


class BaseRecibo6H(unittest.TestCase):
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

    def _seed_finalizada_350(self, os_id=21):
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, equipamento, defeito, valor_total, sinal, saldo,
                 itens_detalhes, data, status, status_entrega, data_entrega,
                 data_finalizacao)
            VALUES (?, 'Cliente Teste', 'Carretilha Teste', 'Revisao completa',
                    350, 150, 200, '[["Rolamento",2]]', '03/11/2026',
                    'FINALIZADO', 'PENDENTE', '', '09/12/2026')
            """,
            (os_id,),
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
        self.conn.commit()

    def _seed_historico_finalizacao(self, os_id, manutencao):
        self.conn.execute(
            """
            INSERT INTO historico_os (os_id, status_anterior, status_novo, acao,
                                      manutencao_preventiva)
            VALUES (?, 'EM ANDAMENTO', 'FINALIZADO', 'FINALIZACAO', ?)
            """,
            (os_id, json.dumps({"manutencao": manutencao}, ensure_ascii=False)),
        )
        self.conn.commit()

    def _concluir(self, os_id=21, pagamentos=(("PIX", 200),)):
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste):
            return util_recibo.concluir_entrega_os(
                (os_id,), pagamentos_entrega=list(pagamentos)
            )

    def _gerar(self, os_id=21, nome="recibo.pdf"):
        destino = os.path.join(self.tempdir.name, nome)
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste), patch.object(
            util_recibo, "enviar_arquivo_para_drive_usuario"
        ), patch.object(util_recibo.os, "startfile", create=True):
            util_recibo.gerar_recibo_entrega((os_id,), destino)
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

    def _linha(self, os_id):
        return self.conn.execute(
            "SELECT status, status_entrega, data_entrega, data_finalizacao "
            "FROM orcamentos_aguardo WHERE id=?",
            (os_id,),
        ).fetchone()

    def _contar_fluxo(self, trecho):
        return self.conn.execute(
            "SELECT COUNT(*) FROM fluxo_caixa WHERE descricao LIKE ?",
            (f"%{trecho}%",),
        ).fetchone()[0]


class TestReciboEntrega6H(BaseRecibo6H):
    def test_recibo_com_dados_persistidos_e_data_de_entrega(self):
        self._seed_finalizada_350()
        self.assertTrue(self._concluir())
        hoje = datetime.now().strftime("%d/%m/%Y")
        texto = self._texto_pdf(self._gerar())
        for esperado in (
            b"Cliente Teste",
            b"Carretilha Teste",
            b"Revisao completa",
            b"2x Rolamento",
            b"Oficina Teste",
            b"Valor Total: R$ 350.00",
            b"Total Recebido: R$ 350.00",
            f"Data de Entrega: {hoje}".encode(),
            b"garantia de 90 \\(noventa\\) dias",
            b"VIA OFICINA",
            b"VIA CLIENTE",
        ):
            self.assertIn(esperado, texto)
        self.assertNotIn(b"03/11/2026", texto)
        self.assertNotIn(b"Saldo Restante", texto)
        self.assertNotIn(b"Proxima revisao preventiva", texto)
        status, _entrega, data_entrega, data_finalizacao = self._linha(21)
        self.assertEqual(status, "ENTREGUE")
        self.assertEqual(data_entrega, hoje)
        self.assertEqual(data_finalizacao, "09/12/2026")

    def test_recibo_com_proxima_revisao_persistida(self):
        self._seed_finalizada_350()
        self._seed_historico_finalizacao(
            21,
            {
                "tipo_intervalo": "6_meses",
                "data_hora_finalizacao": "2026-12-09 10:00:00",
                "proxima_revisao": "09/06/2027",
            },
        )
        self.assertTrue(self._concluir())
        texto = self._texto_pdf(self._gerar())
        self.assertIn(b"Proxima revisao preventiva: 09/06/2027", texto)

    def test_sem_recomendacao_nao_inventa_proxima_revisao(self):
        self._seed_finalizada_350()
        self._seed_historico_finalizacao(
            21,
            {
                "tipo_intervalo": "sem_recomendacao",
                "data_hora_finalizacao": "2026-12-09 10:00:00",
                "proxima_revisao": None,
            },
        )
        self.assertTrue(self._concluir())
        texto = self._texto_pdf(self._gerar())
        self.assertNotIn(b"Proxima revisao preventiva", texto)

    def test_repeticao_sem_duplicidade_e_preserva_mp_6g(self):
        self._seed_finalizada_350()
        self._seed_historico_finalizacao(
            21,
            {
                "tipo_intervalo": "6_meses",
                "data_hora_finalizacao": "2026-12-09 10:00:00",
                "proxima_revisao": "09/06/2027",
            },
        )
        self.assertTrue(self._concluir())
        self.assertEqual(self._contar_fluxo("ENTREGA O.S. 21"), 1)
        self.assertFalse(self._concluir(pagamentos=(("PIX", 200),)))
        self.assertEqual(self._contar_fluxo("ENTREGA O.S. 21"), 1)
        # Reimpressao do recibo nao finaliza novamente nem duplica historico.
        self._texto_pdf(self._gerar(nome="recibo_reimpressao.pdf"))
        historico = self.conn.execute(
            "SELECT manutencao_preventiva FROM historico_os "
            "WHERE os_id=21 AND acao='FINALIZACAO'"
        ).fetchall()
        self.assertEqual(len(historico), 1)
        mp = json.loads(historico[0][0])["manutencao"]
        self.assertEqual(mp["proxima_revisao"], "09/06/2027")
        self.assertEqual(mp["data_hora_finalizacao"], "2026-12-09 10:00:00")
        self.assertEqual(self._contar_fluxo("ENTREGA O.S. 21"), 1)

    def test_falha_geracao_pdf_nao_desfaz_entrega(self):
        self._seed_finalizada_350()
        self.assertTrue(self._concluir())
        destino_invalido = os.path.join(
            self.tempdir.name, "pasta_inexistente", "recibo.pdf"
        )
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste), patch.object(
            util_recibo, "enviar_arquivo_para_drive_usuario"
        ), patch.object(util_recibo.os, "startfile", create=True):
            with self.assertRaises(Exception):
                util_recibo.gerar_recibo_entrega((21,), destino_invalido)
        self.assertEqual(self._linha(21)[0], "ENTREGUE")
        # Nova tentativa valida continua possivel apos a falha.
        texto = self._texto_pdf(self._gerar())
        self.assertIn(b"Total Recebido: R$ 350.00", texto)

    def test_gerar_recibo_antes_da_entrega_e_bloqueado(self):
        self._seed_finalizada_350()
        with patch.object(util_recibo, "get_db_connection", self.conexao_teste):
            with self.assertRaises(ValueError):
                util_recibo.gerar_recibo_entrega(
                    (21,), os.path.join(self.tempdir.name, "cedo.pdf")
                )
        self.assertEqual(self._linha(21)[0], "FINALIZADO")

    def test_recibo_legado_com_saldo_mostra_saldo_restante(self):
        self._seed_finalizada_350(os_id=22)
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET status='ENTREGUE', "
            "status_entrega='ENTREGUE', data_entrega='08/12/2026' WHERE id=22"
        )
        self.conn.commit()
        texto = self._texto_pdf(self._gerar(os_id=22, nome="recibo22.pdf"))
        self.assertIn(b"Total Recebido: R$ 150.00", texto)
        self.assertIn(b"Saldo Restante: R$ 200.00", texto)
        self.assertIn(b"Data de Entrega: 08/12/2026", texto)


if __name__ == "__main__":
    unittest.main()
