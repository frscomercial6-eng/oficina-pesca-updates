# -*- coding: utf-8 -*-
"""Fase 6R: isolamento dos ciclos de abandono e integridade do dossie historico.

Cobre migracao legada idempotente, identidade propria de cada ciclo,
separacao de prorrogacoes/notificacoes/comunicacoes/respostas/anexos e
periodos de ausencia entre ciclos, PDF com dois ciclos nos tres idiomas,
higienizacao de prorrogacoes na destinacao administrativa, reversao
REPROVADO -> APROVADO, nova reprovacao em ciclo independente, rollback da
reprovacao generica e idempotencia das operacoes.
"""

import json
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import config
import core.acompanhamento_os_service as acomp
import core.gestao_os_repository as gestao_repository
import core.gestao_os_service as gestao_service
import core.os_repository as os_repository
import core.pdf_dossie_abandono as pdf_dossie

RAIZ = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 1, 1, 12, 0, 0).astimezone()


def _dias(n):
    return T0 + timedelta(days=n)


class BaseAbandono6R(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(
            """
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
            );
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, valor_total REAL, sinal REAL,
                saldo REAL, itens_detalhes TEXT, data TEXT, status TEXT,
                status_entrega TEXT, data_finalizacao TEXT, data_entrega TEXT,
                dados_adicionais TEXT, manutencao_preventiva TEXT,
                resumo_equipamento_defeito TEXT
            );
            CREATE TABLE historico_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                status_anterior TEXT, status_novo TEXT, acao TEXT, usuario TEXT,
                data_hora TEXT, detalhes TEXT, dados_adicionais TEXT,
                manutencao_preventiva TEXT, documento_tipo TEXT
            );
            CREATE TABLE dados_oficina (
                id INTEGER PRIMARY KEY, nome_oficina TEXT, endereco_oficina TEXT,
                telefone_oficina TEXT, cidade_oficina TEXT, logo_path TEXT
            );
            INSERT INTO dados_oficina VALUES (1, 'Oficina Teste', 'Rua X', '11999990000', '', '');
            """
        )
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        self.conn.commit()
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.addCleanup(self.conn.close)
        for alvo in (acomp, os_repository, config, pdf_dossie, gestao_repository):
            patcher = patch.object(alvo, "get_db_connection", self.conexao_teste)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher_anexos = patch.object(
            acomp, "_obter_anexo_dir", lambda: os.path.join(self.tempdir.name, "anexos")
        )
        patcher_anexos.start()
        self.addCleanup(patcher_anexos.stop)
        os.makedirs(os.path.join(self.tempdir.name, "anexos"), exist_ok=True)
        self.relogio = [T0]
        patcher_relogio = patch.object(acomp, "_agora", lambda: self.relogio[0])
        patcher_relogio.start()
        self.addCleanup(patcher_relogio.stop)

    @contextmanager
    def conexao_teste(self):
        try:
            yield self.conn
        except Exception:
            self.conn.rollback()
            raise

    def _ir_para(self, quando):
        self.relogio[0] = quando

    def _seed_os(self, os_id, status="REPROVADO", status_entrega="", data_entrega=""):
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, itens_detalhes, data, status,
                 status_entrega, data_finalizacao, data_entrega, dados_adicionais)
            VALUES (?, 'Cliente Teste', '11999990000', 'Carretilha Teste',
                    'Revisao completa', 350, 150, 200, '[]', '01/01/2026',
                    ?, ?, '', ?, '{}')
            """,
            (os_id, status, status_entrega, data_entrega),
        )
        self.conn.commit()

    def _contar(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()[0]

    def _criar_ciclo1(self, os_id):
        self._seed_os(os_id)
        self._ir_para(T0)
        acomp_id = acomp.criar_acompanhamento_os(
            int(os_id), "Cliente Teste", "11999990000",
            data_entrada_fisica=acomp._iso(T0), usuario="TESTE",
            origem_ciclo="ORCAMENTO_REPROVADO", orcamento_id=int(os_id),
            documento_tipo="ORCAMENTO",
        )
        self.assertIsNotNone(acomp_id)
        return acomp_id

    def _reabrir_ciclo(self, os_id, quando):
        self._ir_para(quando)
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        acomp_id = acomp.criar_acompanhamento_os_a_partir_orcamento(
            os_id=int(os_id), cliente="Cliente Teste", telefone="11999990000",
            origem_ciclo="ORCAMENTO_REPROVADO", orcamento_id=int(os_id),
            documento_tipo="ORCAMENTO", usuario="TESTE", cursor=cursor,
        )
        self.conn.commit()
        self.assertIsNotNone(acomp_id)
        return acomp_id

    def _reverter(self, os_id, dias):
        self._ir_para(_dias(dias))
        ok = acomp.reverter_acompanhamento_por_aprovacao_posterior(
            int(os_id), usuario="TESTE", motivo="aprovacao posterior"
        )
        self.assertTrue(ok)

    def _anexo_txt(self, nome, conteudo):
        caminho = os.path.join(self.tempdir.name, nome)
        with open(caminho, "w", encoding="utf-8") as fh:
            fh.write(conteudo)
        return caminho

    def _pdf_valido(self, nome="dossie_base.pdf"):
        caminho = os.path.join(self.tempdir.name, nome)
        with open(caminho, "wb") as fh:
            fh.write(b"%PDF-1.4\n% arquivo minimo para validacao\n")
        return caminho

    def _ciclos(self, os_id):
        return acomp.listar_ciclos_acompanhamento(int(os_id))

    def _texto_pdf(self, caminho):
        from pypdf import PdfReader

        leitor = PdfReader(caminho)
        return "\n".join(str(p.extract_text() or "") for p in leitor.pages)


class TestMigracaoLegada6R(unittest.TestCase):
    """Banco pre-6R (sem identidade de ciclo) migra sem perder registros."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript(
            """
            CREATE TABLE historico_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                status_anterior TEXT, status_novo TEXT, acao TEXT, usuario TEXT,
                data_hora TEXT, detalhes TEXT, dados_adicionais TEXT,
                manutencao_preventiva TEXT, documento_tipo TEXT
            );
            CREATE TABLE acompanhamento_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                cliente TEXT, telefone_cliente_whatsapp TEXT,
                data_entrada_fisica TEXT, entrada_exata INTEGER,
                data_legada_estimativa TEXT, pendente_validacao INTEGER,
                dias_efetivos_acumulados REAL, marco_inicio_ultimo_periodo TEXT,
                etapa TEXT, situacao_custodia TEXT,
                data_saida_custodia TEXT, data_encerramento_administrativo TEXT,
                motivo_encerramento TEXT,
                destino_decisao TEXT, destino_executada INTEGER,
                destino_comprovante TEXT, caminho_pdf_dossie TEXT,
                config_jurisdicao TEXT, usuario_ultima_alteracao TEXT,
                data_ultima_alteracao TEXT, origem_ciclo TEXT, orcamento_id INTEGER,
                autorizacao_cliente TEXT, autorizacao_data_hora TEXT,
                autorizacao_responsavel TEXT, autorizacao_conteudo TEXT
            );
            CREATE TABLE prorrogacao_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                contato_data_hora TEXT, justificativa TEXT,
                prazo_concedido_dias_corridos INTEGER, data_inicio_pausa TEXT,
                data_fim_pausa TEXT, data_limite TEXT,
                dias_efetivos_no_inicio_da_pausa REAL, responsavel TEXT, situacao TEXT
            );
            CREATE TABLE notificacao_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                tipo_evento TEXT, canal TEXT, destinatario TEXT,
                data_planejada TEXT, data_tentativa TEXT, resultado TEXT,
                responsavel TEXT, resposta_cliente TEXT, tentativa_numero INTEGER,
                documento_tipo TEXT, periodo_id INTEGER
            );
            CREATE TABLE anexo_abandono (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                historico_id INTEGER, nome_arquivo TEXT, caminho_arquivo TEXT,
                tipo TEXT, usuario TEXT, data_registro TEXT
            );
            CREATE TABLE periodo_ausencia_retorno (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                marco_dias INTEGER, periodo_inicio TEXT, periodo_fim TEXT,
                situacao TEXT, dias_efetivos_no_inicio REAL, usuario TEXT,
                data_ultima_alteracao TEXT
            );
            """
        )
        entrada = _dias(0).isoformat()
        encerramento = _dias(100).isoformat()
        self.conn.execute(
            """
            INSERT INTO acompanhamento_os
            (os_id, cliente, dias_efetivos_acumulados, data_entrada_fisica,
             data_encerramento_administrativo, motivo_encerramento, etapa,
             situacao_custodia, origem_ciclo)
            VALUES (301, 'Legado', 100, ?, ?, 'REVERTIDO_APROVACAO', 'concluida', 'em_custodia', 'ORCAMENTO_REPROVADO')
            """,
            (entrada, encerramento),
        )
        self.conn.execute(
            "INSERT INTO prorrogacao_os (os_id, justificativa, situacao) VALUES (301, 'LEGADO_PRORROG', 'cancelada')"
        )
        self.conn.execute(
            "INSERT INTO notificacao_os (os_id, tipo_evento, data_planejada, resultado) VALUES (301, 'MARCO_90', '2026-04-01', 'planejado')"
        )
        self.conn.execute(
            "INSERT INTO anexo_abandono (os_id, nome_arquivo, caminho_arquivo) VALUES (301, 'legado.txt', '/tmp/legado.txt')"
        )
        self.conn.execute(
            "INSERT INTO periodo_ausencia_retorno (os_id, marco_dias, situacao) VALUES (301, 90, 'aberto')"
        )
        self.conn.execute(
            "INSERT INTO historico_os (os_id, acao, data_hora) VALUES (301, 'ANTES', '2025-12-01 10:00:00')"
        )
        self.conn.execute(
            "INSERT INTO historico_os (os_id, acao, data_hora) VALUES (301, 'DENTRO', ?)",
            ((_dias(50)).strftime("%Y-%m-%d %H:%M:%S"),),
        )
        self.conn.commit()
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)

    @contextmanager
    def _conexao(self):
        yield self.conn

    def test_legado_sem_ciclo_migra_preservando(self):
        with patch.object(acomp, "get_db_connection", self._conexao):
            cursor = self.conn.cursor()
            acomp.garantir_tabelas_acompanhamento(cursor)
            self.conn.commit()

            cols_acomp = {r[1] for r in self.conn.execute("PRAGMA table_info(acompanhamento_os)")}
            self.assertIn("ciclo_atual_id", cols_acomp)
            self.assertIn("numero_ciclo_atual", cols_acomp)
            for tabela in ("prorrogacao_os", "notificacao_os", "anexo_abandono",
                           "periodo_ausencia_retorno", "historico_os"):
                cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({tabela})")}
                self.assertIn("ciclo_id", cols, tabela)

            ciclos = self.conn.execute(
                "SELECT id, numero_ciclo, motivo_encerramento, dias_efetivos_final FROM acompanhamento_os_ciclo WHERE os_id = 301"
            ).fetchall()
            self.assertEqual(len(ciclos), 1)
            ciclo_id, numero, motivo, dias_final = ciclos[0]
            self.assertEqual(numero, 1)
            self.assertEqual(motivo, "REVERTIDO_APROVACAO")
            self.assertEqual(float(dias_final), 100.0)

            acomp_row = self.conn.execute(
                "SELECT ciclo_atual_id, numero_ciclo_atual FROM acompanhamento_os WHERE os_id = 301"
            ).fetchone()
            self.assertEqual((acomp_row[0], acomp_row[1]), (ciclo_id, 1))

            for tabela in ("prorrogacao_os", "notificacao_os", "anexo_abandono", "periodo_ausencia_retorno"):
                self.assertEqual(
                    self.conn.execute(f"SELECT ciclo_id FROM {tabela} WHERE os_id = 301").fetchone()[0],
                    ciclo_id, tabela,
                )
            hist = dict(self.conn.execute("SELECT acao, ciclo_id FROM historico_os WHERE os_id = 301").fetchall())
            self.assertIsNone(hist["ANTES"])
            self.assertEqual(hist["DENTRO"], ciclo_id)

            # Historico/registros originais preservados integralmente.
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM historico_os WHERE os_id = 301").fetchone()[0], 2)
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM prorrogacao_os WHERE os_id = 301").fetchone()[0], 1)

    def test_migracao_idempotente(self):
        cursor = self.conn.cursor()
        for _ in range(3):
            acomp.garantir_tabelas_acompanhamento(cursor)
            self.conn.commit()
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM acompanhamento_os_ciclo WHERE os_id = 301").fetchone()[0], 1
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM prorrogacao_os WHERE os_id = 301").fetchone()[0], 1
        )


class TestIsolamentoCiclos6R(BaseAbandono6R):
    def _montar_dois_ciclos(self, os_id):
        """Ciclo 1 (T0..+100d, revertido) e ciclo 2 aberto em +100d."""
        self._criar_ciclo1(os_id)
        ciclo1 = self._ciclos(os_id)[-1]
        self._ir_para(_dias(60))
        prorrog1 = acomp.registrar_prorrogacao(
            int(os_id), acomp._iso(_dias(60)), "JUSTIFICATIVA_CICLO1", 10, "RESP",
            usuario="TESTE",
        )
        self.assertIsNotNone(prorrog1)
        notif1 = acomp.registrar_notificacao(
            int(os_id), "MARCO_75", "WHATSAPP", "11999990000", "2026-03-17",
            resultado=acomp.NOTIFICACAO_PLANEJADO, responsavel="TESTE",
        )
        self.assertIsNotNone(notif1)
        self._ir_para(_dias(90))
        periodo1 = acomp.abrir_periodo_ausencia(int(os_id), 90, 90.0, usuario="TESTE")
        self.assertIsNotNone(periodo1)
        anexo1 = acomp.registrar_anexo_abandono(
            int(os_id), self._anexo_txt(f"anexo1_{os_id}.txt", "TEXTO_CICLO1"), "comprovante", "TESTE"
        )
        self.assertIsNotNone(anexo1)

        self._reverter(os_id, 100)
        self._reabrir_ciclo(os_id, _dias(100))
        ciclo2 = self._ciclos(os_id)[-1]
        self.assertNotEqual(ciclo1["id"], ciclo2["id"])
        return ciclo1, ciclo2, prorrog1, notif1, periodo1, anexo1

    def test_ciclos_tem_identidade_propria_e_historico_preservado(self):
        ciclo1, ciclo2, prorrog1, notif1, periodo1, _anexo1 = self._montar_dois_ciclos(201)
        ciclos = self._ciclos(201)
        self.assertEqual([c["numero_ciclo"] for c in ciclos], [1, 2])
        self.assertEqual(ciclos[0]["motivo_encerramento"], "REVERTIDO_APROVACAO")
        # 60 dias ate a pausa + 30 dias apos a retomada (+70d..+100d) = 90.
        self.assertEqual(float(ciclos[0]["dias_efetivos_final"]), 90.0)
        self.assertIsNotNone(ciclos[0]["data_encerramento"])
        self.assertIsNone(ciclos[1]["data_encerramento"])
        atual = acomp.obter_ciclo_atual(201)
        self.assertEqual(atual["id"], ciclo2["id"])

        # Prorrogacao do ciclo 1: materializada como vencida na reversao
        # (a pausa terminou em +70d, antes da reversao em +100d), preservada.
        self.assertEqual(
            self.conn.execute("SELECT situacao, ciclo_id FROM prorrogacao_os WHERE id = ?", (prorrog1,)).fetchone(),
            ("vencida", ciclo1["id"]),
        )
        self.assertEqual(acomp.listar_prorrogacoes_abandono(201), [])
        self.assertEqual(len(acomp.listar_prorrogacoes_abandono(201, incluir_todos_ciclos=True)), 1)
        self.assertEqual(len(acomp.listar_prorrogacoes_abandono(201, ciclo_id=ciclo1["id"])), 1)

        self._ir_para(_dias(110))
        prorrog2 = acomp.registrar_prorrogacao(
            201, acomp._iso(_dias(110)), "JUSTIFICATIVA_CICLO2", 5, "RESP", usuario="TESTE"
        )
        self.assertIsNotNone(prorrog2)
        atuais = acomp.listar_prorrogacoes_abandono(201)
        self.assertEqual(len(atuais), 1)
        self.assertEqual(atuais[0]["justificativa"], "JUSTIFICATIVA_CICLO2")
        self.assertEqual(atuais[0]["ciclo_id"], ciclo2["id"])
        self.assertEqual(len(acomp.listar_prorrogacoes_abandono(201, incluir_todos_ciclos=True)), 2)

    def test_notificacoes_separadas_por_ciclo(self):
        ciclo1, ciclo2, _p1, notif1, _per1, _an1 = self._montar_dois_ciclos(202)
        self.assertFalse(acomp.ja_notificado(202, "MARCO_75", "2026-03-17"))
        notif2 = acomp.registrar_notificacao(
            202, "MARCO_75", "WHATSAPP", "11999990000", "2026-03-17",
            resultado=acomp.NOTIFICACAO_PLANEJADO, responsavel="TESTE2",
        )
        self.assertIsNotNone(notif2)
        self.assertTrue(acomp.ja_notificado(202, "MARCO_75", "2026-03-17"))
        self.assertIsNone(
            acomp.registrar_notificacao(
                202, "MARCO_75", "WHATSAPP", "11999990000", "2026-03-17",
                resultado=acomp.NOTIFICACAO_PLANEJADO, responsavel="TESTE2",
            )
        )
        atuais = acomp.listar_notificacoes_abandono(202)
        self.assertEqual([n["id"] for n in atuais], [notif2])
        todas = acomp.listar_notificacoes_abandono(202, incluir_todos_ciclos=True)
        self.assertEqual(len(todas), 2)
        self.assertEqual(
            self.conn.execute("SELECT ciclo_id FROM notificacao_os WHERE id = ?", (notif1,)).fetchone()[0],
            ciclo1["id"],
        )
        self.assertEqual(
            self.conn.execute("SELECT ciclo_id FROM notificacao_os WHERE id = ?", (notif2,)).fetchone()[0],
            ciclo2["id"],
        )
        # Atualizar notificacao antiga por fluxo do ciclo atual e recusado.
        self.assertFalse(acomp.atualizar_resultado_notificacao(notif1, "enviado", "x"))
        self.assertEqual(
            self.conn.execute("SELECT resultado FROM notificacao_os WHERE id = ?", (notif1,)).fetchone()[0],
            "planejado",
        )

    def test_periodos_e_respostas_separados_por_ciclo(self):
        ciclo1, ciclo2, _p1, _n1, periodo1, _an1 = self._montar_dois_ciclos(203)
        # Periodo aberto do ciclo 1 nao e reaproveitado no ciclo 2.
        self.assertIsNone(acomp.obter_periodo_aberto(203, 90))
        self._ir_para(_dias(115))
        periodo2 = acomp.abrir_periodo_ausencia(203, 90, 15.0, usuario="TESTE")
        self.assertIsNotNone(periodo2)
        self.assertNotEqual(periodo2, periodo1)
        # Idempotencia dentro do mesmo ciclo.
        self.assertEqual(acomp.abrir_periodo_ausencia(203, 90, 15.0, usuario="TESTE"), periodo2)
        self.assertEqual(
            self.conn.execute("SELECT ciclo_id, situacao, periodo_fim FROM periodo_ausencia_retorno WHERE id = ?", (periodo1,)).fetchone(),
            (ciclo1["id"], "aberto", None),
        )
        self.assertEqual([p["id"] for p in acomp.listar_periodos_ausencia(203)], [periodo2])
        self.assertEqual(len(acomp.listar_periodos_ausencia(203, incluir_todos_ciclos=True)), 2)

        # Resposta no periodo novo nao altera o periodo antigo.
        hist_id = acomp.registrar_resposta_cliente_periodo(
            203, periodo2, "Cliente respondeu no ciclo 2", usuario="TESTE"
        )
        self.assertIsNotNone(hist_id)
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM periodo_ausencia_retorno WHERE id = ?", (periodo2,)).fetchone()[0],
            "resposta_recebida",
        )
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM periodo_ausencia_retorno WHERE id = ?", (periodo1,)).fetchone()[0],
            "aberto",
        )
        # Resposta direcionada ao periodo antigo e recusada neste ciclo.
        self.assertIsNone(
            acomp.registrar_resposta_cliente_periodo(203, periodo1, "tarde demais", usuario="TESTE")
        )
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM periodo_ausencia_retorno WHERE id = ?", (periodo1,)).fetchone()[0],
            "aberto",
        )
        self.assertEqual(self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id = 203 AND acao = 'RESPOSTA_CLIENTE'"), 1)
        self.assertFalse(acomp.atualizar_situacao_periodo(periodo1, "comunicacao_tentada", "TESTE"))
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM periodo_ausencia_retorno WHERE id = ?", (periodo1,)).fetchone()[0],
            "aberto",
        )

        # Vinculo notificacao<->periodo so dentro do mesmo ciclo.
        notif2 = acomp.registrar_notificacao(
            203, "MARCO_90", "WHATSAPP", "11999990000", "2026-04-10",
            resultado=acomp.NOTIFICACAO_PLANEJADO, responsavel="TESTE", periodo_id=periodo1,
        )
        self.assertIsNotNone(notif2)
        self.assertIsNone(
            self.conn.execute("SELECT periodo_id FROM notificacao_os WHERE id = ?", (notif2,)).fetchone()[0]
        )
        self.assertFalse(acomp.vincular_notificacao_ao_periodo(notif2, periodo1))
        self.assertTrue(acomp.vincular_notificacao_ao_periodo(notif2, periodo2))

    def test_anexos_separados_por_ciclo(self):
        ciclo1, ciclo2, _p1, _n1, _per1, anexo1 = self._montar_dois_ciclos(204)
        self.assertEqual([a["id"] for a in acomp.listar_anexos_abandono(204)], [])
        self._ir_para(_dias(120))
        anexo2 = acomp.registrar_anexo_abandono(
            204, self._anexo_txt("anexo2_204.txt", "TEXTO_CICLO2"), "comprovante", "TESTE"
        )
        self.assertIsNotNone(anexo2)
        atuais = acomp.listar_anexos_abandono(204)
        self.assertEqual([a["id"] for a in atuais], [anexo2])
        self.assertEqual(atuais[0]["ciclo_id"], ciclo2["id"])
        todos = acomp.listar_anexos_abandono(204, incluir_todos_ciclos=True)
        self.assertEqual(len(todos), 2)
        self.assertEqual(
            self.conn.execute("SELECT ciclo_id FROM anexo_abandono WHERE id = ?", (anexo1,)).fetchone()[0],
            ciclo1["id"],
        )
        self.assertTrue(os.path.isfile(acomp.obter_caminho_anexo(anexo1)))

    def test_dias_do_ciclo_novo_independentes_e_residuo_antigo_nao_contamina(self):
        ciclo1, ciclo2, prorrog1, _n1, _per1, _an1 = self._montar_dois_ciclos(205)
        self._ir_para(_dias(130))
        self.assertEqual(acomp.calcular_dias_efetivos(205), 30.0)
        # Residuo simulado: prorrogacao antiga reativada com fim no passado.
        self.conn.execute(
            "UPDATE prorrogacao_os SET situacao = 'ativa', data_fim_pausa = ? WHERE id = ?",
            (acomp._iso(_dias(70)), prorrog1),
        )
        self.conn.commit()
        acomp.obter_acompanhamento_os(205)
        # Nao materializada pelo ciclo novo nem altera o relogio.
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM prorrogacao_os WHERE id = ?", (prorrog1,)).fetchone()[0],
            "ativa",
        )
        self.assertEqual(acomp.calcular_dias_efetivos(205), 30.0)
        self.assertTrue(acomp.encerrar_prorrogacao(prorrog1, "vencida", usuario="TESTE"))
        self.assertEqual(acomp.calcular_dias_efetivos(205), 30.0)
        acomp_row = acomp.obter_acompanhamento_os(205)
        self.assertEqual(float(acomp_row["dias_efetivos_acumulados"]), 0.0)
        self.assertEqual(acomp_row["numero_ciclo_atual"], 2)

    def test_reversao_idempotente_fecha_ciclo(self):
        self._criar_ciclo1(206)
        self._reverter(206, 100)
        self._reverter(206, 120)
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id = 206 AND acao = 'ABANDONO_REVERTIDO_APROVACAO'"), 1
        )
        acomp_row = acomp.obter_acompanhamento_os(206)
        self.assertEqual(float(acomp_row["dias_efetivos_acumulados"]), 100.0)
        self.assertIsNone(acomp_row["marco_inicio_ultimo_periodo"])
        ciclos = self._ciclos(206)
        self.assertEqual(len(ciclos), 1)
        self.assertEqual(float(ciclos[0]["dias_efetivos_final"]), 100.0)

    def test_nova_reprovacao_apos_reversao_inicia_ciclo_independente(self):
        ciclo1, _ciclo2, prorrog1, _n1, _per1, _an1 = self._montar_dois_ciclos(207)
        self.conn.execute("UPDATE orcamentos_aguardo SET status = 'APROVADO' WHERE id = 207")
        self.conn.commit()
        self._ir_para(_dias(150))
        # Reverter apenas o ciclo 2 recem-aberto para testar nova reprovacao apos reversao.
        self._reverter(207, 150)
        self.conn.execute("UPDATE orcamentos_aguardo SET status = 'APROVADO' WHERE id = 207")
        self.conn.commit()
        self._ir_para(_dias(160))
        gestao_service.mudar_status_orcamento(207, "REPROVADO")
        acomp_row = acomp.obter_acompanhamento_os(207)
        self.assertEqual(acomp_row["numero_ciclo_atual"], 3)
        self.assertEqual(float(acomp_row["dias_efetivos_acumulados"]), 0.0)
        ciclos = self._ciclos(207)
        self.assertEqual([c["numero_ciclo"] for c in ciclos], [1, 2, 3])
        self.assertEqual(ciclos[2]["origem_ciclo"], "ORCAMENTO_REPROVADO")
        self.assertEqual(
            self.conn.execute("SELECT ciclo_id FROM prorrogacao_os WHERE id = ?", (prorrog1,)).fetchone()[0],
            ciclo1["id"],
        )

    def test_destinacao_com_prorrogacao_ativa(self):
        self._criar_ciclo1(208)
        self._ir_para(_dias(190))
        prorrog = acomp.registrar_prorrogacao(
            208, acomp._iso(_dias(190)), "DEST_COM_PAUSA_ATIVA", 10, "RESP", usuario="TESTE"
        )
        self.assertIsNotNone(prorrog)
        ok = acomp.encerrar_acompanhamento_administrativo(
            208, "SUCATA", usuario="TESTE", caminho_pdf_dossie=self._pdf_valido("dest208.pdf")
        )
        self.assertTrue(ok)
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM prorrogacao_os WHERE id = ?", (prorrog,)).fetchone()[0],
            "cancelada",
        )
        acomp_row = acomp.obter_acompanhamento_os(208)
        self.assertIsNone(acomp_row["marco_inicio_ultimo_periodo"])
        self.assertEqual(float(acomp_row["dias_efetivos_acumulados"]), 190.0)
        ciclo = self._ciclos(208)[-1]
        self.assertEqual(ciclo["motivo_encerramento"], "DESTINACAO_ADMINISTRATIVA")
        self.assertEqual(float(ciclo["dias_efetivos_final"]), 190.0)
        # Avancar o relogio nao materializa a pausa cancelada nem retoma a contagem.
        self._ir_para(_dias(230))
        self.assertEqual(acomp.calcular_dias_efetivos(208), 190.0)
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id = 208 AND acao = 'PRORROGACAO_VENCIDA'"), 0
        )
        # Repeticao idempotente.
        self.assertTrue(
            acomp.encerrar_acompanhamento_administrativo(
                208, "SUCATA", usuario="TESTE", caminho_pdf_dossie=self._pdf_valido("dest208.pdf")
            )
        )
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id = 208 AND acao = 'ENCERRAMENTO_ADMINISTRATIVO'"), 1
        )

    def test_destinacao_com_prorrogacao_vencida_nao_materializada(self):
        self._criar_ciclo1(209)
        self._ir_para(_dias(185))
        prorrog = acomp.registrar_prorrogacao(
            209, acomp._iso(_dias(185)), "DEST_PAUSA_VENCIDA", 5, "RESP", usuario="TESTE"
        )
        self.assertIsNotNone(prorrog)
        self._ir_para(_dias(195))
        # Ainda nao materializada no banco antes do encerramento.
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM prorrogacao_os WHERE id = ?", (prorrog,)).fetchone()[0],
            "ativa",
        )
        ok = acomp.encerrar_acompanhamento_administrativo(
            209, "SUCATA", usuario="TESTE", caminho_pdf_dossie=self._pdf_valido("dest209.pdf")
        )
        self.assertTrue(ok)
        self.assertEqual(
            self.conn.execute("SELECT situacao FROM prorrogacao_os WHERE id = ?", (prorrog,)).fetchone()[0],
            "vencida",
        )
        acomp_row = acomp.obter_acompanhamento_os(209)
        self.assertEqual(float(acomp_row["dias_efetivos_acumulados"]), 190.0)
        self.assertIsNone(acomp_row["marco_inicio_ultimo_periodo"])
        self._ir_para(_dias(240))
        self.assertEqual(acomp.calcular_dias_efetivos(209), 190.0)

    def test_rollback_reprovacao_generica_quando_falha(self):
        self._seed_os(210, status="EM_ATENDIMENTO")
        self._ir_para(T0)
        with patch.object(acomp, "encerrar_ciclo_orcamento", side_effect=RuntimeError("falha simulada")):
            with self.assertRaises(RuntimeError):
                gestao_service.mudar_status_orcamento(210, "REPROVADO")
        self.assertEqual(
            self.conn.execute("SELECT status FROM orcamentos_aguardo WHERE id = 210").fetchone()[0],
            "EM_ATENDIMENTO",
        )
        self.assertEqual(self._contar("SELECT COUNT(*) FROM acompanhamento_os WHERE os_id = 210"), 0)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM acompanhamento_os_ciclo WHERE os_id = 210"), 0)
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id = 210 AND acao = 'REPROVACAO'"), 0
        )

    def test_idempotencia_operacoes(self):
        self._criar_ciclo1(211)
        cursor = self.conn.cursor()
        self.assertIsNone(
            acomp.criar_acompanhamento_os_a_partir_orcamento(
                os_id=211, cliente="Cliente Teste", telefone="11999990000",
                origem_ciclo="ORCAMENTO_REPROVADO", orcamento_id=211,
                documento_tipo="ORCAMENTO", usuario="TESTE", cursor=cursor,
            )
        )
        self.assertEqual(len(self._ciclos(211)), 1)
        p1 = acomp.abrir_periodo_ausencia(211, 75, 75.0, usuario="TESTE")
        p2 = acomp.abrir_periodo_ausencia(211, 75, 75.0, usuario="TESTE")
        self.assertEqual(p1, p2)
        n1 = acomp.registrar_notificacao(
            211, "MARCO_75", "WHATSAPP", "11999990000", "2026-03-17",
            resultado=acomp.NOTIFICACAO_PLANEJADO, responsavel="TESTE",
        )
        n2 = acomp.registrar_notificacao(
            211, "MARCO_75", "WHATSAPP", "11999990000", "2026-03-17",
            resultado=acomp.NOTIFICACAO_PLANEJADO, responsavel="TESTE",
        )
        self.assertIsNotNone(n1)
        self.assertIsNone(n2)
        for _ in range(2):
            acomp.garantir_tabelas_acompanhamento(self.conn.cursor())
            self.conn.commit()
        self.assertEqual(len(self._ciclos(211)), 1)


class TestPdfDoisCiclos6R(BaseAbandono6R):
    def _preparar(self, os_id):
        self._criar_ciclo1(os_id)
        self._ir_para(_dias(60))
        acomp.registrar_prorrogacao(
            int(os_id), acomp._iso(_dias(60)), "PRORROG_CICLO1_PDF", 10, "RESP", usuario="TESTE"
        )
        self._ir_para(_dias(75))
        acomp.abrir_periodo_ausencia(int(os_id), 75, 75.0, usuario="TESTE")
        acomp.registrar_anexo_abandono(
            int(os_id), self._anexo_txt(f"pdf1_{os_id}.txt", "TEXTO_ANEXO_CICLO1"), "comprovante", "TESTE"
        )
        self._reverter(os_id, 90)
        self._reabrir_ciclo(os_id, _dias(90))
        self._ir_para(_dias(100))
        acomp.registrar_prorrogacao(
            int(os_id), acomp._iso(_dias(100)), "PRORROG_CICLO2_PDF", 5, "RESP", usuario="TESTE"
        )
        acomp.registrar_anexo_abandono(
            int(os_id), self._anexo_txt(f"pdf2_{os_id}.txt", "TEXTO_ANEXO_CICLO2"), "comprovante", "TESTE"
        )

    def _gerar(self, os_id, nome, idioma):
        saida = os.path.join(self.tempdir.name, nome)
        pdf_dossie.gerar_pdf_dossie_abandono(int(os_id), saida, idioma=idioma)
        self.assertGreater(os.path.getsize(saida), 0)
        return self._texto_pdf(saida)

    def test_pdf_dois_ciclos_pt_br(self):
        self._preparar(220)
        texto = self._gerar(220, "dossie_6r_pt.pdf", "pt_BR")
        self.assertIn("CICLO 1 DE ACOMPANHAMENTO", texto)
        self.assertIn("(ciclo anterior)", texto)
        self.assertIn("CICLO 2 DE ACOMPANHAMENTO", texto)
        self.assertIn("(ciclo atual)", texto)
        self.assertIn("PRORROG_CICLO1_PDF", texto)
        self.assertIn("PRORROG_CICLO2_PDF", texto)
        self.assertIn("TEXTO_ANEXO_CICLO1", texto)
        self.assertIn("TEXTO_ANEXO_CICLO2", texto)
        self.assertIn("PERÍODOS DE AUSÊNCIA DE RETORNO", texto)
        self.assertIn("Ciclo atual: 2 de 2", texto)

    def test_pdf_dois_ciclos_en_e_es(self):
        self._preparar(221)
        texto_en = self._gerar(221, "dossie_6r_en.pdf", "en_US")
        self.assertIn("TRACKING CYCLE 1", texto_en)
        self.assertIn("(previous cycle)", texto_en)
        self.assertIn("TRACKING CYCLE 2", texto_en)
        self.assertIn("(current cycle)", texto_en)
        self.assertNotIn("CICLO 1 DE ACOMPANHAMENTO", texto_en)

        texto_es = self._gerar(221, "dossie_6r_es.pdf", "es_UY")
        self.assertIn("CICLO 1 DE SEGUIMIENTO", texto_es)
        self.assertIn("CICLO 2 DE SEGUIMIENTO", texto_es)
        self.assertNotIn("TRACKING CYCLE 1", texto_es)


class TestFronteiras6T(BaseAbandono6R):
    """Testes específicos Fase 6T para fronteiras entre ciclos e datas inválidas."""

    def test_ciclo_boundary_fronteira_timestamp_identico(self):
        """6S-01: fronteira com timestamps idênticos vai ao ciclo mais recente."""
        self._criar_ciclo1(301)
        # Ciclo 1: entrada em T0, encerramento em +90d
        self._ir_para(_dias(90))
        # Reverter fecha ciclo 1
        self._reverter(301, 90)
        # Ciclo 2: nova entrada em +90d (mesmo timestamp do encerramento)
        self._reabrir_ciclo(301, _dias(90))
        # Evento exatamente na fronteira - usa o clock mockado
        self._ir_para(_dias(90))
        acomp.registrar_historico_os(
            os_id=301, status_novo="TESTE", acao="FRONTEIRA",
            usuario="TESTE", detalhes="Evento na fronteira",
        )
        # Migração (backfill) deve atribuir ao ciclo 2 (mais recente)
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        self.conn.commit()
        hist = os_repository.obter_historico_os(301)
        ev = next(h for h in hist if h["acao"] == "FRONTEIRA")
        ciclos = self._ciclos(301)
        self.assertEqual(ev.get("ciclo_id"), ciclos[-1]["id"])

    def test_ciclo_ciclos_sobrepostos_prevalece_recente(self):
        """6S-01: ciclos sobrepostos (dados anômalos) vão ao mais recente."""
        self._criar_ciclo1(302)
        # Simular ciclo 2 com início antes do fim do ciclo 1 (dados sujos)
        cursor = self.conn.cursor()
        cursor.execute(
            "UPDATE acompanhamento_os_ciclo SET data_inicio = ? WHERE os_id = 302 AND numero_ciclo = 2",
            (acomp._iso(_dias(60)),),
        )
        self.conn.commit()
        # Evento em +70d (dentro da sobreposição)
        self._ir_para(_dias(70))
        acomp.registrar_historico_os(
            os_id=302, status_novo="TESTE", acao="SOBREPOSTO",
            usuario="TESTE", detalhes="Evento na sobreposição",
        )
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        self.conn.commit()
        hist = os_repository.obter_historico_os(302)
        ev = next(h for h in hist if h["acao"] == "SOBREPOSTO")
        ciclos = self._ciclos(302)
        self.assertEqual(ev.get("ciclo_id"), ciclos[-1]["id"])

    def test_datas_ausentes_invalidas_mantidas_sem_ciclo(self):
        """6S-02: eventos sem data válida permanecem sem ciclo identificado."""
        self._criar_ciclo1(303)
        self._ir_para(_dias(90))
        self._reverter(303, 90)
        self._reabrir_ciclo(303, _dias(90))
        # Inserir evento com data malformada direto no banco
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO historico_os (os_id, acao, data_hora) VALUES (303, 'SEM_DATA', 'data_invalida')"
        )
        self.conn.commit()
        # Migração não deve atribuir ciclo
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        self.conn.commit()
        hist = os_repository.obter_historico_os(303)
        ev = next(h for h in hist if h["acao"] == "SEM_DATA")
        self.assertIsNone(ev.get("ciclo_id"))
        # PDF deve colocar na seção "sem ciclo" (tem 2 ciclos, data inválida -> sem_ciclo)
        import core.pdf_dossie_abandono as pdf_dossie
        self.tempdir = tempfile.TemporaryDirectory()
        out = os.path.join(self.tempdir.name, "test_sem_data.pdf")
        pdf_dossie.gerar_pdf_dossie_abandono(303, out, idioma="pt_BR")
        from pypdf import PdfReader
        leitor = PdfReader(out)
        texto = "\n".join(str(p.extract_text() or "") for p in leitor.pages)
        self.assertIn("REGISTROS SEM CICLO DEFINIDO (legados)", texto)

    def test_datas_formato_diferente_iso_parseavel(self):
        """Datas em formato ISO parseável são aceitas e classificadas."""
        self._criar_ciclo1(304)
        # Inserir direto no banco com formato ISO válido
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO historico_os (os_id, acao, data_hora) VALUES (304, 'ISO_FORMAT', '2026-01-15T10:30:00+00:00')"
        )
        self.conn.commit()
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        self.conn.commit()
        hist = os_repository.obter_historico_os(304)
        ev = next(h for h in hist if h["acao"] == "ISO_FORMAT")
        self.assertIsNotNone(ev.get("ciclo_id"))


class TestI18n6R(unittest.TestCase):
    def test_paridade_textos_dossie_e_locales(self):
        textos = pdf_dossie._TEXTOS_DOSSIE
        chaves_pt = set(textos["pt_BR"])
        for loc, d in textos.items():
            self.assertEqual(set(d), chaves_pt, loc)
            for chave, valor in d.items():
                self.assertTrue(str(valor).strip(), f"{loc}:{chave}")
                self.assertEqual(
                    set(re.findall(r"\{(\w+)\}", valor)),
                    set(re.findall(r"\{(\w+)\}", textos["pt_BR"][chave])),
                    f"{loc}:{chave}",
                )
        locales = {}
        for loc in ("pt_BR", "en_US", "es_UY"):
            locales[loc] = json.loads((RAIZ / "locales" / f"{loc}.json").read_text(encoding="utf-8"))
        self.assertEqual(set(locales["pt_BR"]), set(locales["en_US"]))
        self.assertEqual(set(locales["pt_BR"]), set(locales["es_UY"]))
        for loc, d in locales.items():
            self.assertIn("abandono_det_ciclo", d, loc)
            self.assertEqual(set(re.findall(r"\{(\w+)\}", d["abandono_det_ciclo"])), {"valor"}, loc)


if __name__ == "__main__":
    unittest.main()
