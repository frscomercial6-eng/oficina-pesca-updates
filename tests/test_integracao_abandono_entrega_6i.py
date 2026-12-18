# -*- coding: utf-8 -*-
"""Integracao 6I: acompanhamento de abandono x entrega normal x devolucao REPROVADO.

Banco sintetico isolado (memoria/arquivo temporario); nenhum dado real e tocado.
Gatilho de criacao: a operacao de entrada fisica do servico e testada aqui;
a ligacao a um evento de UI permanece pendente de decisao de negocio (ver
relatorio da fase) porque nao existe check-in de entrada no codigo atual.
"""

import os
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import config
import core.acompanhamento_os_service as acomp
import core.os_repository as os_repository
import util_recibo


class BaseAbandono6I(unittest.TestCase):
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
                status_entrega TEXT, data_finalizacao TEXT, data_entrega TEXT
            );
            CREATE TABLE historico_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                status_anterior TEXT, status_novo TEXT, acao TEXT, usuario TEXT,
                data_hora TEXT, detalhes TEXT, dados_adicionais TEXT,
                manutencao_preventiva TEXT, documento_tipo TEXT
            );
            CREATE TABLE dados_oficina (
                id INTEGER PRIMARY KEY, nome_oficina TEXT, endereco_oficina TEXT,
                telefone_oficina TEXT, cidade_oficina TEXT
            );
            INSERT INTO dados_oficina VALUES (1, 'Oficina Teste', 'Rua X', '11999990000', '');
            """
        )
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        self.conn.commit()
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.addCleanup(self.conn.close)
        for alvo in (util_recibo, acomp, os_repository, config):
            patcher = patch.object(alvo, "get_db_connection", self.conexao_teste)
            patcher.start()
            self.addCleanup(patcher.stop)

    @contextmanager
    def conexao_teste(self):
        try:
            yield self.conn
        except Exception:
            self.conn.rollback()
            raise

    # ---------- sementes ----------
    def _seed_os(self, os_id, status, status_entrega="", data_finalizacao="09/12/2026"):
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, itens_detalhes, data, status,
                 status_entrega, data_finalizacao, data_entrega)
            VALUES (?, 'Cliente Teste', '11999990000', 'Carretilha Teste',
                    'Revisao completa', 350, 150, 200, '[]', '03/10/2026',
                    ?, ?, ?, '')
            """,
            (os_id, status, status_entrega, data_finalizacao),
        )
        for valor, metodo in ((50, "PIX"), (100, "CARTAO")):
            self.conn.execute(
                """
                INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
                VALUES ('03/10/2026', ?, 'ENTRADA', ?, 'ORDEM DE SERVICO', ?)
                """,
                (f"SINAL O.S. {os_id} - Cliente Teste [APROVACAO] [{metodo}]", valor, metodo),
            )
        if str(status).upper().startswith("REPROVA"):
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

    def _criar_acompanhamento(self, os_id, dias_acumulados=0.0):
        acomp_id = acomp.criar_acompanhamento_os(
            os_id=int(os_id),
            cliente="Cliente Teste",
            telefone="11999990000",
            entrada_exata=1,
            pendente_validacao=0,
            usuario="TESTE",
        )
        self.assertIsNotNone(acomp_id)
        # Congela a contagem em valor deterministico (marco NULL = dias exatos).
        self.conn.execute(
            "UPDATE acompanhamento_os SET dias_efetivos_acumulados=?, "
            "marco_inicio_ultimo_periodo=NULL WHERE os_id=?",
            (dias_acumulados, os_id),
        )
        self.conn.commit()
        return acomp_id

    def _acompanhamento(self, os_id):
        return acomp.obter_acompanhamento_os(int(os_id))

    def _ids_ativos(self):
        return sorted(int(a["os_id"]) for a in acomp.obter_acompanhamentos_ativos())

    def _contar(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()[0]

    def _linha_os(self, os_id):
        return self.conn.execute(
            "SELECT status, status_entrega, data_entrega FROM orcamentos_aguardo WHERE id=?",
            (os_id,),
        ).fetchone()


class TestCriacaoEMarcos(BaseAbandono6I):
    def test_01_criacao_na_entrada_fisica(self):
        self._seed_os(41, "EM ANDAMENTO")
        self._criar_acompanhamento(41, dias_acumulados=10)
        a = self._acompanhamento(41)
        self.assertEqual(a["situacao_custodia"], "em_custodia")
        self.assertEqual(a["etapa"], "primeira")
        self.assertIsNone(a["data_saida_custodia"])
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41 AND acao='ENTRADA_FISICA'"),
            1,
        )

    def test_02_criacao_idempotente_sem_duplicacao(self):
        self._seed_os(41, "EM ANDAMENTO")
        self._criar_acompanhamento(41)
        segundo = acomp.criar_acompanhamento_os(
            os_id=41, cliente="Cliente Teste", telefone="11999990000", usuario="TESTE"
        )
        self.assertIsNone(segundo)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM acompanhamento_os WHERE os_id=41"), 1)
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41 AND acao='ENTRADA_FISICA'"),
            1,
        )

    def test_03_ativo_antes_dos_75_dias(self):
        self._seed_os(41, "EM ANDAMENTO")
        self._criar_acompanhamento(41, dias_acumulados=10)
        self.assertIn(41, self._ids_ativos())
        self.assertEqual(acomp.calcular_dias_efetivos(41), 10.0)
        self.assertEqual(acomp.marcos_atingidos(41), [])
        self.assertEqual(acomp.etapa_atual(10), "primeira")

    def test_04_aviso_marco_75(self):
        self._seed_os(41, "EM ANDAMENTO")
        self._criar_acompanhamento(41, dias_acumulados=75)
        tipos = [m["tipo"] for m in acomp.marcos_atingidos(41)]
        self.assertIn("AVISO_75", tipos)
        self.assertNotIn("ALERTA_90", tipos)
        self.assertIn(41, self._ids_ativos())

    def test_05_alerta_marco_90(self):
        self._seed_os(41, "EM ANDAMENTO")
        self._criar_acompanhamento(41, dias_acumulados=90)
        tipos = [m["tipo"] for m in acomp.marcos_atingidos(41)]
        self.assertIn("ALERTA_90", tipos)
        self.assertEqual(acomp.etapa_atual(90), "segunda")
        self.assertIn(41, self._ids_ativos())


class TestSaidaCustodia(BaseAbandono6I):
    def test_06_entrega_normal_encerra_custodia(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=95)
        self.assertTrue(
            util_recibo.concluir_entrega_os((41,), pagamentos_entrega=[("PIX", 200)])
        )
        a = self._acompanhamento(41)
        self.assertEqual(a["situacao_custodia"], "saida_registrada")
        self.assertTrue(a["data_saida_custodia"])
        self.assertIsNone(a["marco_inicio_ultimo_periodo"])
        self.assertEqual(float(a["dias_efetivos_acumulados"]), 95.0)
        self.assertNotIn(41, self._ids_ativos())
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41 AND acao='SAIDA_CUSTODIA'"),
            1,
        )

    def test_07_devolucao_reprovada_encerra_custodia(self):
        self._seed_os(42, "REPROVADO")
        self._criar_acompanhamento(42, dias_acumulados=95)
        self.assertTrue(util_recibo.registrar_devolucao_reprovada((42,), usuario="TESTE"))
        a = self._acompanhamento(42)
        self.assertEqual(a["situacao_custodia"], "saida_registrada")
        self.assertTrue(a["data_saida_custodia"])
        self.assertNotIn(42, self._ids_ativos())
        # 15/16: status preservado e nenhum pagamento novo
        self.assertEqual(self._linha_os(42), ("REPROVADO", "DEVOLVIDA", datetime.now().strftime("%d/%m/%Y")))
        self.assertEqual(self._contar("SELECT COUNT(*) FROM fluxo_caixa"), 2)

    def test_08_finalizada_sem_entrega_permanece_ativa(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=95)
        self.assertIn(41, self._ids_ativos())
        self.assertEqual(self._acompanhamento(41)["situacao_custodia"], "em_custodia")

    def test_09_reprovada_sem_devolucao_permanece_ativa(self):
        self._seed_os(42, "REPROVADO")
        self._criar_acompanhamento(42, dias_acumulados=95)
        self.assertIn(42, self._ids_ativos())
        self.assertEqual(self._acompanhamento(42)["situacao_custodia"], "em_custodia")

    def test_11_historico_permanece_consultavel(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=95)
        util_recibo.concluir_entrega_os((41,), pagamentos_entrega=[("PIX", 200)])
        acoes = [h["acao"] for h in os_repository.obter_historico_os(41)]
        self.assertIn("ENTRADA_FISICA", acoes)
        self.assertIn("SAIDA_CUSTODIA", acoes)
        # Acompanhamento continua consultavel mesmo fora dos ativos.
        self.assertIsNotNone(self._acompanhamento(41))

    def test_12_reimpressao_nao_altera_custodia_nem_historico(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=95)
        util_recibo.concluir_entrega_os((41,), pagamentos_entrega=[("PIX", 200)])
        antes = self._acompanhamento(41)
        total_hist = self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41")
        destino = os.path.join(self.tempdir.name, "recibo.pdf")
        with patch.object(util_recibo, "enviar_arquivo_para_drive_usuario"), patch.object(
            util_recibo.os, "startfile", create=True
        ):
            util_recibo.gerar_recibo_entrega((41,), destino)
        depois = self._acompanhamento(41)
        self.assertEqual(depois["data_saida_custodia"], antes["data_saida_custodia"])
        self.assertEqual(depois["situacao_custodia"], "saida_registrada")
        self.assertEqual(self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41"), total_hist)

    def test_13_repetir_entrega_nao_duplica_saida(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=95)
        self.assertTrue(util_recibo.concluir_entrega_os((41,), pagamentos_entrega=[("PIX", 200)]))
        self.assertFalse(util_recibo.concluir_entrega_os((41,), pagamentos_entrega=[("PIX", 200)]))
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41 AND acao='SAIDA_CUSTODIA'"),
            1,
        )
        self.assertEqual(self._contar("SELECT COUNT(*) FROM fluxo_caixa WHERE descricao LIKE 'ENTREGA%'"), 1)

    def test_14_repetir_devolucao_nao_duplica_saida(self):
        self._seed_os(42, "REPROVADO")
        self._criar_acompanhamento(42, dias_acumulados=95)
        self.assertTrue(util_recibo.registrar_devolucao_reprovada((42,), usuario="TESTE"))
        self.assertFalse(util_recibo.registrar_devolucao_reprovada((42,), usuario="TESTE"))
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=42 AND acao='SAIDA_CUSTODIA'"),
            1,
        )
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=42 AND acao='DEVOLUCAO_REPROVADA'"),
            1,
        )

    def test_17_entrega_normal_preserva_fluxo_financeiro(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=95)
        util_recibo.concluir_entrega_os(
            (41,), pagamentos_entrega=[("PIX", 120), ("DINHEIRO", 80)]
        )
        rows = self.conn.execute(
            "SELECT valor, metodo_pagamento FROM fluxo_caixa WHERE descricao LIKE 'ENTREGA O.S. 41%' ORDER BY id"
        ).fetchall()
        self.assertEqual(rows, [(120.0, "PIX"), (80.0, "DINHEIRO")])
        self.assertEqual(self._linha_os(41)[0], "ENTREGUE")
        self.assertTrue(self._linha_os(41)[2])

    def test_18_falha_na_saida_faz_rollback_da_entrega(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=95)
        with patch.object(
            acomp, "registrar_saida_custodia", side_effect=RuntimeError("falha simulada")
        ), self.assertRaises(RuntimeError):
            util_recibo.concluir_entrega_os((41,), pagamentos_entrega=[("PIX", 200)])
        self.assertEqual(self._linha_os(41)[0], "FINALIZADO")
        self.assertEqual(self._contar("SELECT COUNT(*) FROM fluxo_caixa WHERE descricao LIKE 'ENTREGA%'"), 0)
        self.assertEqual(self._acompanhamento(41)["situacao_custodia"], "em_custodia")
        self.assertIn(41, self._ids_ativos())

    def test_entrega_sem_acompanhamento_eh_compativel(self):
        # Sem acompanhamento (bases antigas): entrega conclui sem encerramento ficticio.
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self.assertTrue(util_recibo.concluir_entrega_os((41,), pagamentos_entrega=[("PIX", 200)]))
        self.assertIsNone(self._acompanhamento(41))
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41 AND acao='SAIDA_CUSTODIA'"),
            0,
        )

    def test_22_encerramento_administrativo_distinto_da_saida(self):
        self._seed_os(41, "FINALIZADO", status_entrega="PENDENTE")
        self._criar_acompanhamento(41, dias_acumulados=180)
        dossie = Path(self.tempdir.name) / "dossie.pdf"
        dossie.write_bytes(b"%PDF-1.4 conteudo sintetico")
        self.assertTrue(
            acomp.encerrar_acompanhamento_administrativo(
                41, destino_decisao="VENDA_AUTORIZADA", caminho_pdf_dossie=str(dossie)
            )
        )
        a = self._acompanhamento(41)
        self.assertTrue(a["data_encerramento_administrativo"])
        self.assertIsNone(a["data_saida_custodia"])  # saida fisica continua distinta
        self.assertEqual(a["situacao_custodia"], "em_custodia")
        self.assertIn(41, [x["os_id"] for x in acomp.obter_acompanhamentos_finalizados()])
        self.assertNotIn(41, self._ids_ativos())
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=41 AND acao='SAIDA_CUSTODIA'"),
            0,
        )


class TestCardLegadoEMigracoes(BaseAbandono6I):
    def test_21_card_legado_respeita_devolucao_e_variante(self):
        self._seed_os(42, "REPROVADO")
        self._seed_os(43, "REPROVADA")
        self._seed_os(44, "FINALIZADO", status_entrega="PENDENTE")
        dados = config.listar_os_rejeitados_abandono_dashboard()
        ids = {int(i["os_id"]) for i in dados["itens_card"]}
        self.assertIn(42, ids)
        self.assertIn(43, ids)  # variante REPROVADA incluida
        self.assertNotIn(44, ids)  # FINALIZADA nao entra no card de rejeitados
        util_recibo.registrar_devolucao_reprovada((42,), usuario="TESTE")
        dados = config.listar_os_rejeitados_abandono_dashboard()
        ids = {int(i["os_id"]) for i in dados["itens_card"]}
        self.assertNotIn(42, ids)  # DEVOLVIDA explicitamente excluida
        self.assertIn(43, ids)

    def test_19_banco_novo_recebe_tabelas(self):
        caminho = os.path.join(self.tempdir.name, "banco_novo.db")
        conn_novo = sqlite3.connect(caminho)
        cursor = conn_novo.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        tabelas = {
            r[0]
            for r in cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        conn_novo.close()
        for esperada in (
            "acompanhamento_os",
            "acompanhamento_orcamento",
            "prorrogacao_os",
            "notificacao_os",
            "anexo_abandono",
            "periodo_ausencia_retorno",
        ):
            self.assertIn(esperada, tabelas)

    def test_20_banco_antigo_recebe_apenas_faltantes(self):
        caminho = os.path.join(self.tempdir.name, "banco_antigo.db")
        conn = sqlite3.connect(caminho)
        conn.execute(
            "CREATE TABLE orcamentos_aguardo (id INTEGER PRIMARY KEY, cliente TEXT, status TEXT)"
        )
        conn.execute("INSERT INTO orcamentos_aguardo VALUES (7, 'Legado', 'FINALIZADO')")
        conn.commit()
        cursor = conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        conn.commit()
        # Dados antigos preservados; estruturas criadas; repeticao idempotente.
        self.assertEqual(
            conn.execute("SELECT cliente, status FROM orcamentos_aguardo WHERE id=7").fetchone(),
            ("Legado", "FINALIZADO"),
        )
        acomp.garantir_tabelas_acompanhamento(cursor)
        conn.commit()
        tabelas = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        self.assertIn("acompanhamento_os", tabelas)
        conn.close()

    def test_inicializar_banco_cria_tabelas_em_banco_novo(self):
        caminho = os.path.join(self.tempdir.name, "inicializa.db")
        with patch.object(config, "CAMINHO_BANCO", caminho), patch.object(
            config, "_restaurar_banco_por_backup_se_necessario", return_value=(False, "")
        ):
            config.inicializar_banco()
        conn = sqlite3.connect(caminho)
        tabelas = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        conn.close()
        for esperada in ("acompanhamento_os", "acompanhamento_orcamento", "prorrogacao_os"):
            self.assertIn(esperada, tabelas)


if __name__ == "__main__":
    unittest.main()
