# -*- coding: utf-8 -*-
"""Fase 6P: reversao REPROVADO -> APROVADO, novos ciclos independentes,
protecao dos caminhos genericos de status e o teste integrado de retomada
ate 180 dias efetivos.

Banco sintetico isolado em memoria (nenhuma migracao roda em banco real),
diretorio temporario para o PDF valido e relogio mutavel via monkeypatch de
`acompanhamento_os_service._agora`. O `pdv.py` nao e alterado.
"""

import inspect
import json
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import config
import core.acompanhamento_os_service as acomp
import core.gestao_os_repository as gestao_repository
import core.gestao_os_service as gestao_service
import core.os_repository as os_repository
import core.pdf_dossie_abandono as pdf_dossie
import tela_os
import gestao_os

RAIZ = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 1, 1, 12, 0, 0).astimezone()


class BaseAbandono6P(unittest.TestCase):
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
        for alvo in (acomp, os_repository, config, tela_os, pdf_dossie, gestao_repository):
            patcher = patch.object(alvo, "get_db_connection", self.conexao_teste)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher_anexos = patch.object(
            acomp, "_obter_anexo_dir", lambda: os.path.join(self.tempdir.name, "anexos")
        )
        patcher_anexos.start()
        self.addCleanup(patcher_anexos.stop)
        os.makedirs(os.path.join(self.tempdir.name, "anexos"), exist_ok=True)
        # Relogio mutavel: toda a logica de datas do servico usa _agora().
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
        for valor, metodo in ((50, "PIX"), (100, "CARTAO")):
            self.conn.execute(
                """
                INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
                VALUES ('03/01/2026', ?, 'ENTRADA', ?, 'ORDEM DE SERVICO', ?)
                """,
                (f"SINAL O.S. {os_id} - Cliente Teste [APROVACAO] [{metodo}]", valor, metodo),
            )
        self.conn.commit()

    def _contar(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()[0]

    def _criar_em(self, os_id, quando, origem="ORCAMENTO_REPROVADO", documento_tipo="ORCAMENTO"):
        self._seed_os(os_id, status="REPROVADO" if origem == "ORCAMENTO_REPROVADO" else "FINALIZADO")
        self._ir_para(quando)
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        acomp_id = acomp.criar_acompanhamento_os_a_partir_orcamento(
            os_id=int(os_id),
            cliente="Cliente Teste",
            telefone="11999990000",
            origem_ciclo=origem,
            orcamento_id=int(os_id),
            documento_tipo=documento_tipo,
            usuario="TESTE",
            cursor=cursor,
        )
        self.conn.commit()
        self.assertIsNotNone(acomp_id)
        return acomp_id

    def _criar_novo_ciclo(self, os_id, quando, origem, documento_tipo):
        self._ir_para(quando)
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        novo_id = acomp.criar_acompanhamento_os_a_partir_orcamento(
            os_id=int(os_id),
            cliente="Cliente Teste",
            telefone="11999990000",
            origem_ciclo=origem,
            orcamento_id=int(os_id),
            documento_tipo=documento_tipo,
            usuario="TESTE",
            cursor=cursor,
        )
        self.conn.commit()
        return novo_id

    def _pdf_valido(self, nome="dossie_valido.pdf"):
        caminho = os.path.join(self.tempdir.name, nome)
        with open(caminho, "wb") as fh:
            fh.write(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
        return caminho

    def _fluxo_count(self, os_id):
        return self._contar(
            "SELECT COUNT(*) FROM fluxo_caixa WHERE descricao LIKE ?", (f"%O.S. {os_id} -%",)
        )


class TestIntegrado180DepoisRetomada6P(BaseAbandono6P):
    def test_sequencia_completa_ate_180_apos_retomada(self):
        os_id = 201
        self._criar_em(os_id, T0)

        # 170 dias efetivos corridos desde a reprovacao.
        self._ir_para(T0 + timedelta(days=170))
        self.assertAlmostEqual(acomp.calcular_dias_efetivos(os_id), 170.0, delta=0.01)

        # Prorrogacao valida de 10 dias corridos.
        prorrogacao_id = acomp.registrar_prorrogacao(
            os_id=os_id,
            contato_data_hora=acomp._iso(T0 + timedelta(days=170)),
            justificativa="Cliente pediu prazo",
            prazo_concedido_dias_corridos=10,
            responsavel="TESTE",
        )
        self.assertIsNotNone(prorrogacao_id)
        fim_pausa = T0 + timedelta(days=180)
        pdf = self._pdf_valido()

        # Durante a pausa: contagem travada em 170 e destinacao bloqueada.
        self._ir_para(T0 + timedelta(days=175))
        self.assertEqual(acomp.calcular_dias_efetivos(os_id), 170.0)
        self.assertFalse(
            acomp.encerrar_acompanhamento_administrativo(
                os_id, "SUCATA", usuario="TESTE", caminho_pdf_dossie=pdf
            )
        )
        self.assertIsNone(acomp.obter_acompanhamento_os(os_id)["data_encerramento_administrativo"])

        # 179 dias efetivos (9 apos a retomada): ainda bloqueado.
        self._ir_para(fim_pausa + timedelta(days=9))
        self.assertAlmostEqual(acomp.calcular_dias_efetivos(os_id), 179.0, delta=0.01)
        self.assertFalse(
            acomp.encerrar_acompanhamento_administrativo(
                os_id, "SUCATA", usuario="TESTE", caminho_pdf_dossie=pdf
            )
        )

        # 180 dias efetivos: retomada materializada em data_fim_pausa e
        # destinacao finalmente permitida.
        self._ir_para(fim_pausa + timedelta(days=10))
        self.assertAlmostEqual(acomp.calcular_dias_efetivos(os_id), 180.0, delta=0.01)
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "vencida",
        )
        a = acomp.obter_acompanhamento_os(os_id)
        marco = acomp._parse_iso(a["marco_inicio_ultimo_periodo"])
        self.assertLess(abs((marco - fim_pausa).total_seconds()), 2)
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='PRORROGACAO_VENCIDA'",
                (os_id,),
            ),
            1,
        )

        self.assertTrue(
            acomp.encerrar_acompanhamento_administrativo(
                os_id, "SUCATA", usuario="TESTE", caminho_pdf_dossie=pdf
            )
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertTrue(a["data_encerramento_administrativo"])
        self.assertEqual(a["destino_decisao"], "SUCATA")
        self.assertEqual(a["etapa"], "concluida")
        # Custodia fisica nao e alterada pela destinacao administrativa.
        self.assertEqual(a["situacao_custodia"], "em_custodia")
        self.assertIsNone(a["data_saida_custodia"])
        self.assertIsNone(a["motivo_encerramento"])
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os "
                "WHERE os_id=? AND acao='ENCERRAMENTO_ADMINISTRATIVO'",
                (os_id,),
            ),
            1,
        )
        self.assertNotIn(os_id, [x["os_id"] for x in acomp.obter_acompanhamentos_ativos()])

        # Idempotencia: repetir nao duplica historico nem altera o destino.
        self.assertTrue(
            acomp.encerrar_acompanhamento_administrativo(
                os_id, "OUTRO", usuario="TESTE", caminho_pdf_dossie=pdf
            )
        )
        a2 = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(a2["destino_decisao"], "SUCATA")
        self.assertEqual(a2["data_encerramento_administrativo"], a["data_encerramento_administrativo"])
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os "
                "WHERE os_id=? AND acao='ENCERRAMENTO_ADMINISTRATIVO'",
                (os_id,),
            ),
            1,
        )


class TestReversao6P(BaseAbandono6P):
    def test_reversao_congela_dias_e_retira_de_ativos_idempotente(self):
        os_id = 211
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=100))
        fluxo_antes = self._fluxo_count(os_id)

        self.assertTrue(
            acomp.reverter_acompanhamento_por_aprovacao_posterior(
                os_id, usuario="TESTE", motivo="aprovacao posterior do cliente"
            )
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertAlmostEqual(float(a["dias_efetivos_acumulados"]), 100.0, delta=0.01)
        self.assertIsNone(a["marco_inicio_ultimo_periodo"])
        self.assertEqual(a["motivo_encerramento"], "REVERTIDO_APROVACAO")
        self.assertTrue(a["data_encerramento_administrativo"])
        self.assertEqual(a["situacao_custodia"], "em_custodia")
        self.assertIsNone(a["data_saida_custodia"])
        self.assertNotIn(os_id, [x["os_id"] for x in acomp.obter_acompanhamentos_ativos()])
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ABANDONO_REVERTIDO_APROVACAO'",
                (os_id,),
            ),
            1,
        )
        self.assertEqual(self._fluxo_count(os_id), fluxo_antes)

        # Repeticao: sem historico duplicado e sem mover o congelamento.
        self._ir_para(T0 + timedelta(days=130))
        self.assertTrue(
            acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE")
        )
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ABANDONO_REVERTIDO_APROVACAO'",
                (os_id,),
            ),
            1,
        )
        a2 = acomp.obter_acompanhamento_os(os_id)
        self.assertAlmostEqual(float(a2["dias_efetivos_acumulados"]), 100.0, delta=0.01)
        self.assertEqual(acomp.calcular_dias_efetivos(os_id), 100.0)

    def test_ciclo_revertido_com_190_dias_nao_pode_ser_destinado(self):
        os_id = 212
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=190))
        self.assertTrue(acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE"))

        pdf = self._pdf_valido()
        self.assertFalse(
            acomp.encerrar_acompanhamento_administrativo(
                os_id, "SUCATA", usuario="TESTE", caminho_pdf_dossie=pdf
            )
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(a["motivo_encerramento"], "REVERTIDO_APROVACAO")
        self.assertIsNone(a["destino_decisao"])
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ENCERRAMENTO_ADMINISTRATIVO'",
                (os_id,),
            ),
            0,
        )

    def test_aprovacao_durante_prorrogacao_ativa_cancela_sem_retomar(self):
        os_id = 213
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=170))
        prorrogacao_id = acomp.registrar_prorrogacao(
            os_id=os_id,
            contato_data_hora=acomp._iso(T0 + timedelta(days=170)),
            justificativa="Cliente pediu prazo",
            prazo_concedido_dias_corridos=30,
            responsavel="TESTE",
        )
        self.assertIsNotNone(prorrogacao_id)

        self._ir_para(T0 + timedelta(days=180))  # dentro da pausa
        self.assertTrue(acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE"))

        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "cancelada",
        )
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='PRORROGACAO_CANCELADA'",
                (os_id,),
            ),
            1,
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertAlmostEqual(float(a["dias_efetivos_acumulados"]), 170.0, delta=0.01)
        self.assertIsNone(a["marco_inicio_ultimo_periodo"])

        # O relogio nao retoma apos a aprovacao.
        self._ir_para(T0 + timedelta(days=250))
        self.assertEqual(acomp.calcular_dias_efetivos(os_id), 170.0)

    def test_aprovacao_apos_vencimento_nao_materializado_congela_175(self):
        os_id = 214
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=170))
        prorrogacao_id = acomp.registrar_prorrogacao(
            os_id=os_id,
            contato_data_hora=acomp._iso(T0 + timedelta(days=170)),
            justificativa="Cliente pediu prazo",
            prazo_concedido_dias_corridos=10,
            responsavel="TESTE",
        )
        self.assertIsNotNone(prorrogacao_id)

        # 5 dias apos o fim da pausa, sem nenhuma leitura intermediaria:
        # a prorrogacao segue 'ativa' no banco ate a reversao.
        self._ir_para(T0 + timedelta(days=185))
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "ativa",
        )
        self.assertTrue(acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE"))

        # Retomada materializada em data_fim_pausa (170 + 5) e congelada.
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "vencida",
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertAlmostEqual(float(a["dias_efetivos_acumulados"]), 175.0, delta=0.01)
        self.assertIsNone(a["marco_inicio_ultimo_periodo"])
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='PRORROGACAO_VENCIDA'",
                (os_id,),
            ),
            1,
        )

    def test_prorrogacao_em_ciclo_revertido_e_bloqueada(self):
        os_id = 215
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=10))
        self.assertTrue(acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE"))
        self.assertIsNone(
            acomp.registrar_prorrogacao(
                os_id=os_id,
                contato_data_hora=acomp._iso(T0 + timedelta(days=10)),
                justificativa="tarde demais",
                prazo_concedido_dias_corridos=5,
                responsavel="TESTE",
            )
        )
        self.assertEqual(self._contar("SELECT COUNT(*) FROM prorrogacao_os WHERE os_id=?", (os_id,)), 0)

    def test_saida_fisica_anterior_impede_reversao_e_reabertura(self):
        os_id = 216
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=20))
        self.assertTrue(acomp.registrar_saida_custodia(os_id, usuario="TESTE"))

        self.assertFalse(acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE"))
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(a["situacao_custodia"], "saida_registrada")
        self.assertIsNone(a["motivo_encerramento"])
        self.assertIsNone(a["data_encerramento_administrativo"])
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ABANDONO_REVERTIDO_APROVACAO'",
                (os_id,),
            ),
            0,
        )
        # Nem nova reprovacao reabre um ciclo com saida registrada.
        self.assertIsNone(
            self._criar_novo_ciclo(os_id, T0 + timedelta(days=30), "ORCAMENTO_REPROVADO", "ORCAMENTO")
        )
        a2 = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(a2["situacao_custodia"], "saida_registrada")


class TestNovosCiclos6P(BaseAbandono6P):
    def test_nova_reprovacao_apos_reversao_inicia_ciclo_zerado(self):
        os_id = 221
        acomp_id = self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=50))
        self.assertTrue(acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE"))

        mesmo_id = self._criar_novo_ciclo(os_id, T0 + timedelta(days=60), "ORCAMENTO_REPROVADO", "ORCAMENTO")
        self.assertEqual(mesmo_id, acomp_id)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM acompanhamento_os WHERE os_id=?", (os_id,)), 1)
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(float(a["dias_efetivos_acumulados"]), 0.0)
        self.assertIsNone(a["motivo_encerramento"])
        self.assertIsNone(a["data_encerramento_administrativo"])
        self.assertEqual(a["origem_ciclo"], "ORCAMENTO_REPROVADO")
        self.assertEqual(a["situacao_custodia"], "em_custodia")
        marco = acomp._parse_iso(a["marco_inicio_ultimo_periodo"])
        self.assertLess(abs((marco - (T0 + timedelta(days=60))).total_seconds()), 2)
        # Historico integral preservado: 2 ENTRADA_FISICA + 1 reversao.
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ENTRADA_FISICA'", (os_id,)),
            2,
        )
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ABANDONO_REVERTIDO_APROVACAO'",
                (os_id,),
            ),
            1,
        )
        # Contagem independente: 10 dias do novo ciclo, nao 70 do anterior.
        self._ir_para(T0 + timedelta(days=70))
        self.assertAlmostEqual(acomp.calcular_dias_efetivos(os_id), 10.0, delta=0.01)

        # Repeticao da criacao nao duplica linha nem historico.
        self.assertIsNone(
            self._criar_novo_ciclo(os_id, T0 + timedelta(days=70), "ORCAMENTO_REPROVADO", "ORCAMENTO")
        )
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ENTRADA_FISICA'", (os_id,)),
            2,
        )

    def test_finalizado_apos_reversao_inicia_ciclo_sem_herdar_dias(self):
        os_id = 222
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=50))
        self.assertTrue(acomp.reverter_acompanhamento_por_aprovacao_posterior(os_id, usuario="TESTE"))

        novo_id = self._criar_novo_ciclo(os_id, T0 + timedelta(days=80), "OS_FINALIZADA", "OS")
        self.assertIsNotNone(novo_id)
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(a["origem_ciclo"], "OS_FINALIZADA")
        self.assertEqual(float(a["dias_efetivos_acumulados"]), 0.0)
        self.assertEqual(
            self.conn.execute(
                "SELECT documento_tipo FROM historico_os WHERE os_id=? AND acao='ENTRADA_FISICA' "
                "ORDER BY id DESC LIMIT 1",
                (os_id,),
            ).fetchone()[0],
            "OS",
        )
        self._ir_para(T0 + timedelta(days=90))
        self.assertAlmostEqual(acomp.calcular_dias_efetivos(os_id), 10.0, delta=0.01)

    def test_encerramento_legitimo_por_destinacao_nao_reabre(self):
        os_id = 223
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=190))
        pdf = self._pdf_valido()
        self.assertTrue(
            acomp.encerrar_acompanhamento_administrativo(
                os_id, "SUCATA", usuario="TESTE", caminho_pdf_dossie=pdf
            )
        )
        self.assertIsNone(
            self._criar_novo_ciclo(os_id, T0 + timedelta(days=200), "OS_FINALIZADA", "OS")
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(a["destino_decisao"], "SUCATA")
        self.assertIsNone(a["motivo_encerramento"])


class TestTelaAprovacao6P(BaseAbandono6P):
    def _fake_aprovacao(self, num_oc, lancamentos):
        escolha = {"pagamentos": [("PIX", 100)], "operation_id": "op-6p"}
        return SimpleNamespace(
            num_oc=num_oc,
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
            _lancar_financeiro_pos_aprovacao=lambda *_args, **_kwargs: lancamentos.append(1),
            on_save_callback=None,
        )

    def _salvar_aprovado(self, num_oc):
        def _salvar(**kwargs):
            kwargs["cursor"].execute(
                "INSERT OR REPLACE INTO orcamentos_aguardo "
                "(id, cliente, status, dados_adicionais) VALUES (?, 'CLIENTE TESTE', 'APROVADO', '{}')",
                (num_oc,),
            )
            return {"status": "APROVADO", "dados_adicionais": "{}", "manutencao_preventiva": {}}

        return _salvar

    def _chamar_aprovar(self, fake):
        erros = []
        with patch.object(tela_os, "obter_status_anterior_os", return_value="REPROVADO"), patch.object(
            tela_os, "calcular_saldo_pendente_por_recebimentos", return_value=100
        ), patch.object(
            tela_os.messagebox, "showerror", lambda *a, **k: erros.append(a)
        ):
            tela_os.FrmOS.aprovar_os(fake, 100, "Cliente Teste")
        return erros

    def test_aprovar_os_reverte_acompanhamento_na_mesma_transacao(self):
        os_id = 231
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=100))
        fluxo_antes = self._fluxo_count(os_id)
        lancamentos = []
        fake = self._fake_aprovacao(os_id, lancamentos)
        fake.salvar_documento = self._salvar_aprovado(os_id)
        erros = self._chamar_aprovar(fake)
        self.assertEqual(erros, [])

        status = self.conn.execute(
            "SELECT status FROM orcamentos_aguardo WHERE id=?", (os_id,)
        ).fetchone()[0]
        self.assertEqual(status, "APROVADO")
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertEqual(a["motivo_encerramento"], "REVERTIDO_APROVACAO")
        self.assertAlmostEqual(float(a["dias_efetivos_acumulados"]), 100.0, delta=0.01)
        self.assertNotIn(os_id, [x["os_id"] for x in acomp.obter_acompanhamentos_ativos()])
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ABANDONO_REVERTIDO_APROVACAO'",
                (os_id,),
            ),
            1,
        )
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='APROVACAO'", (os_id,)), 1
        )
        self.assertEqual(self._fluxo_count(os_id), fluxo_antes)

    def test_aprovar_os_falha_na_reversao_faz_rollback_integral(self):
        os_id = 232
        self._criar_em(os_id, T0)
        self._ir_para(T0 + timedelta(days=100))
        fluxo_antes = self._fluxo_count(os_id)
        lancamentos = []
        fake = self._fake_aprovacao(os_id, lancamentos)
        fake.salvar_documento = self._salvar_aprovado(os_id)
        with patch.object(
            tela_os,
            "reverter_acompanhamento_aprovacao_service",
            side_effect=RuntimeError("falha simulada na reversao"),
        ):
            erros = self._chamar_aprovar(fake)
        self.assertEqual(len(erros), 1)

        # Nada da aprovacao persistiu: status anterior, historicos e
        # acompanhamento ativo exatamente como antes da tentativa.
        status = self.conn.execute(
            "SELECT status FROM orcamentos_aguardo WHERE id=?", (os_id,)
        ).fetchone()[0]
        self.assertEqual(status, "REPROVADO")
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='APROVACAO'", (os_id,)), 0
        )
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='ABANDONO_REVERTIDO_APROVACAO'",
                (os_id,),
            ),
            0,
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertIsNotNone(a)
        self.assertIsNone(a["motivo_encerramento"])
        self.assertIsNone(a["data_encerramento_administrativo"])
        self.assertEqual(self._fluxo_count(os_id), fluxo_antes)


class TestCaminhosGenericos6P(BaseAbandono6P):
    def test_aprovado_bloqueado_no_caminho_generico(self):
        os_id = 241
        self._criar_em(os_id, T0)
        with self.assertRaises(ValueError):
            gestao_service.mudar_status_orcamento(os_id, "APROVADO")
        status = self.conn.execute(
            "SELECT status FROM orcamentos_aguardo WHERE id=?", (os_id,)
        ).fetchone()[0]
        self.assertEqual(status, "REPROVADO")
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='APROVACAO'", (os_id,)), 0
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertIsNone(a["motivo_encerramento"])
        self.assertIn(os_id, [x["os_id"] for x in acomp.obter_acompanhamentos_ativos()])

    def test_finalizado_bloqueado_no_caminho_generico(self):
        os_id = 242
        self._seed_os(os_id, status="APROVADO")
        with self.assertRaises(ValueError):
            gestao_service.mudar_status_orcamento(os_id, "FINALIZADO")
        status = self.conn.execute(
            "SELECT status FROM orcamentos_aguardo WHERE id=?", (os_id,)
        ).fetchone()[0]
        self.assertEqual(status, "APROVADO")
        self.assertIsNone(acomp.obter_acompanhamento_os(os_id))

    def test_reprovado_generico_executa_fluxo_oficial(self):
        os_id = 243
        self._seed_os(os_id, status="AGUARDANDO ORÇAMENTO")
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        acomp.criar_ou_obter_acompanhamento_orcamento(243, "01/01/2026", usuario="TESTE", cursor=cursor)
        self.conn.commit()
        fluxo_antes = self._fluxo_count(os_id)

        gestao_service.mudar_status_orcamento(os_id, "REPROVADO")

        status = self.conn.execute(
            "SELECT status FROM orcamentos_aguardo WHERE id=?", (os_id,)
        ).fetchone()[0]
        self.assertEqual(status, "REPROVADO")
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='REPROVACAO'", (os_id,)), 1
        )
        a = acomp.obter_acompanhamento_os(os_id)
        self.assertIsNotNone(a)
        self.assertEqual(a["origem_ciclo"], "ORCAMENTO_REPROVADO")
        self.assertEqual(a["situacao_custodia"], "em_custodia")
        ciclo = self.conn.execute(
            "SELECT situacao_ciclo, data_reprovacao FROM acompanhamento_orcamento WHERE orcamento_id=?",
            (os_id,),
        ).fetchone()
        self.assertEqual(ciclo[0], "REPROVADO")
        self.assertTrue(ciclo[1])
        self.assertEqual(self._fluxo_count(os_id), fluxo_antes)

    def test_em_andamento_preserva_comportamento_generico(self):
        os_id = 244
        self._seed_os(os_id, status="AGUARDANDO ORÇAMENTO")
        gestao_service.mudar_status_orcamento(os_id, "EM ANDAMENTO")
        status = self.conn.execute(
            "SELECT status FROM orcamentos_aguardo WHERE id=?", (os_id,)
        ).fetchone()[0]
        self.assertEqual(status, "EM ANDAMENTO")
        self.assertIsNone(acomp.obter_acompanhamento_os(os_id))
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=? AND acao='REPROVACAO'", (os_id,)), 0
        )

    def test_fontes_gestao_sem_bypass_e_chaves_i18n(self):
        fonte_reprovar = inspect.getsource(gestao_os.FrmGestaoOrcamentos.reprovar_os)
        self.assertIn("mudar_status_orcamento", fonte_reprovar)
        self.assertNotIn("SET status = 'REPROVADO'", fonte_reprovar)
        fonte_aplicar = inspect.getsource(gestao_os.FrmGestaoOrcamentos.alterar_status_orcamento)
        self.assertIn("gestao_aprovacao_fluxo_oficial", fonte_aplicar)

        dados = {}
        for loc in ("pt_BR", "en_US", "es_UY"):
            dados[loc] = json.loads((RAIZ / "locales" / f"{loc}.json").read_text(encoding="utf-8"))
        self.assertEqual(set(dados["pt_BR"]), set(dados["en_US"]))
        self.assertEqual(set(dados["pt_BR"]), set(dados["es_UY"]))
        for chave in (
            "gestao_aprovacao_fluxo_oficial",
            "gestao_finalizacao_fluxo_oficial",
            "gestao_reprovar_erro",
        ):
            for loc in dados:
                self.assertTrue(str(dados[loc].get(chave) or "").strip(), f"{loc}:{chave}")
            placeholders = {
                loc: set(re.findall(r"\{(\w+)\}", dados[loc][chave])) for loc in dados
            }
            self.assertEqual(placeholders["pt_BR"], placeholders["en_US"], chave)
            self.assertEqual(placeholders["pt_BR"], placeholders["es_UY"], chave)
        self.assertEqual(set(re.findall(r"\{(\w+)\}", dados["pt_BR"]["gestao_reprovar_erro"])), {"erro"})


if __name__ == "__main__":
    unittest.main()
