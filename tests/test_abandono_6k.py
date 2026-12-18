# -*- coding: utf-8 -*-
"""Fase 6K: abandono ligado aos eventos reais FINALIZADO sem retirada e
orçamento REPROVADO, guarda de 180 dias, dossiê corrigido e card legado.

Banco sintético isolado em memória/arquivo temporário; nenhum dado real é
tocado, nenhuma migração roda em banco real e o `pdv.py` não é alterado.
"""

import inspect
import os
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
import core.os_repository as os_repository
import core.pdf_dossie_abandono as pdf_dossie
import gestao_os
import tela_os
import util_recibo


class _Entry:
    def __init__(self, value=""):
        self._value = value

    def get(self, *_args, **_kwargs):
        return self._value


class BaseAbandono6K(unittest.TestCase):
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
        for alvo in (util_recibo, acomp, os_repository, config, tela_os, pdf_dossie):
            patcher = patch.object(alvo, "get_db_connection", self.conexao_teste)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher_anexos = patch.object(
            acomp, "_obter_anexo_dir", lambda: os.path.join(self.tempdir.name, "anexos")
        )
        patcher_anexos.start()
        self.addCleanup(patcher_anexos.stop)
        os.makedirs(os.path.join(self.tempdir.name, "anexos"), exist_ok=True)

    @contextmanager
    def conexao_teste(self):
        try:
            yield self.conn
        except Exception:
            self.conn.rollback()
            raise

    # ---------- sementes / helpers ----------
    def _seed_os(self, os_id, status, status_entrega="", data_finalizacao="",
                 data="01/10/2026", data_entrega=""):
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, itens_detalhes, data, status,
                 status_entrega, data_finalizacao, data_entrega, dados_adicionais)
            VALUES (?, 'Cliente Teste', '11999990000', 'Carretilha Teste',
                    'Revisao completa', 350, 150, 200, '[]', ?,
                    ?, ?, ?, ?, '{}')
            """,
            (os_id, data, status, status_entrega, data_finalizacao, data_entrega),
        )
        for valor, metodo in ((50, "PIX"), (100, "CARTAO")):
            self.conn.execute(
                """
                INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
                VALUES ('03/10/2026', ?, 'ENTRADA', ?, 'ORDEM DE SERVICO', ?)
                """,
                (f"SINAL O.S. {os_id} - Cliente Teste [APROVACAO] [{metodo}]", valor, metodo),
            )
        self.conn.commit()

    def _historico(self, os_id, acao, status_novo, data_hora):
        self.conn.execute(
            """
            INSERT INTO historico_os (os_id, status_anterior, status_novo, acao,
                                      detalhes, data_hora)
            VALUES (?, 'APROVADO', ?, ?, 'evento sintetico 6k', ?)
            """,
            (os_id, status_novo, acao, data_hora),
        )
        self.conn.commit()

    def _contar(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()[0]

    def _iniciar_contagem(self, os_id, origem, documento_tipo, dias=None):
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
        if dias is not None and acomp_id:
            self.conn.execute(
                "UPDATE acompanhamento_os SET dias_efetivos_acumulados=?, "
                "marco_inicio_ultimo_periodo=NULL WHERE os_id=?",
                (float(dias), int(os_id)),
            )
            self.conn.commit()
        return acomp_id

    def _pdf_sintetico(self, nome, paginas=1):
        from reportlab.pdfgen import canvas as rl_canvas

        caminho = os.path.join(self.tempdir.name, nome)
        c = rl_canvas.Canvas(caminho)
        for i in range(paginas):
            c.drawString(72, 760, f"Pagina anexa {i + 1} {nome}")
            c.showPage()
        c.save()
        return caminho

    def _texto_paginas_pdf(self, caminho):
        from pypdf import PdfReader

        leitor = PdfReader(str(caminho))
        return [(p.extract_text() or "") for p in leitor.pages]


class TestGatilhosServico(BaseAbandono6K):
    def test_finalizado_sem_retirada_inicia_contagem(self):
        self._seed_os(61, "FINALIZADO", status_entrega="PENDENTE",
                      data_finalizacao=datetime.now().strftime("%d/%m/%Y"))
        acomp_id = self._iniciar_contagem(61, "OS_FINALIZADA", "OS")
        self.assertIsNotNone(acomp_id)
        a = acomp.obter_acompanhamento_os(61)
        self.assertEqual(a["origem_ciclo"], "OS_FINALIZADA")
        self.assertEqual(
            self.conn.execute(
                "SELECT documento_tipo FROM historico_os WHERE os_id=61 AND acao='ENTRADA_FISICA'"
            ).fetchone()[0],
            "OS",
        )
        self.assertEqual(a["situacao_custodia"], "em_custodia")
        self.assertTrue(a["data_entrada_fisica"])
        self.assertIn(61, [x["os_id"] for x in acomp.obter_acompanhamentos_ativos()])
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=61 AND acao='ENTRADA_FISICA'"),
            1,
        )

    def test_gatilho_idempotente_duas_chamadas_mesma_tx(self):
        self._seed_os(61, "FINALIZADO", status_entrega="PENDENTE",
                      data_finalizacao=datetime.now().strftime("%d/%m/%Y"))
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        primeiro = acomp.criar_acompanhamento_os_a_partir_orcamento(
            os_id=61, cliente="Cliente Teste", telefone="11999990000",
            origem_ciclo="OS_FINALIZADA", orcamento_id=61, documento_tipo="OS",
            usuario="TESTE", cursor=cursor,
        )
        segundo = acomp.criar_acompanhamento_os_a_partir_orcamento(
            os_id=61, cliente="Cliente Teste", telefone="11999990000",
            origem_ciclo="OS_FINALIZADA", orcamento_id=61, documento_tipo="OS",
            usuario="TESTE", cursor=cursor,
        )
        self.conn.commit()
        self.assertIsNotNone(primeiro)
        self.assertIsNone(segundo)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM acompanhamento_os WHERE os_id=61"), 1)
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=61 AND acao='ENTRADA_FISICA'"),
            1,
        )

    def test_reprovado_sem_os_formal_usa_id_do_orcamento(self):
        self._seed_os(62, "REPROVADO")
        acomp_id = self._iniciar_contagem(62, "ORCAMENTO_REPROVADO", "ORCAMENTO")
        self.assertIsNotNone(acomp_id)
        a = acomp.obter_acompanhamento_os(62)
        self.assertEqual(a["os_id"], 62)
        self.assertEqual(a["origem_ciclo"], "ORCAMENTO_REPROVADO")
        self.assertEqual(
            self.conn.execute(
                "SELECT documento_tipo FROM historico_os WHERE os_id=62 AND acao='ENTRADA_FISICA'"
            ).fetchone()[0],
            "ORCAMENTO",
        )

    def test_emissao_idempotente_sem_iniciar_contagem(self):
        self._seed_os(63, "AGUARDANDO ORÇAMENTO")
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        primeiro = acomp.criar_ou_obter_acompanhamento_orcamento(
            63, "01/12/2026", usuario="TESTE", cursor=cursor
        )
        segundo = acomp.criar_ou_obter_acompanhamento_orcamento(
            63, "05/12/2026", usuario="TESTE", cursor=cursor
        )
        self.conn.commit()
        self.assertEqual(primeiro, segundo)
        self.assertIsNone(acomp.obter_acompanhamento_os(63))
        self.assertEqual(acomp.obter_acompanhamentos_ativos(), [])
        row = self.conn.execute(
            "SELECT data_emissao_original, situacao_ciclo FROM acompanhamento_orcamento WHERE orcamento_id=63"
        ).fetchone()
        self.assertEqual(row, ("01/12/2026", "AGUARDANDO_RESPOSTA"))

    def test_aprovacao_encerrar_ciclo_sem_iniciar_contagem(self):
        self._seed_os(63, "APROVADO")
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        acomp.criar_ou_obter_acompanhamento_orcamento(63, "01/12/2026", usuario="TESTE", cursor=cursor)
        self.assertTrue(
            acomp.encerrar_ciclo_orcamento(63, situacao="APROVADO", usuario="TESTE", cursor=cursor)
        )
        self.conn.commit()
        row = self.conn.execute(
            "SELECT situacao_ciclo, data_aprovacao FROM acompanhamento_orcamento WHERE orcamento_id=63"
        ).fetchone()
        self.assertEqual(row[0], "APROVADO")
        self.assertTrue(row[1])
        self.assertIsNone(acomp.obter_acompanhamento_os(63))


class TestGatilhosTelaOs(BaseAbandono6K):
    def _fake_reprovacao(self, num_oc=71):
        return SimpleNamespace(
            num_oc=num_oc,
            txt_cliente=_Entry("Cliente Teste"),
            txt_fone=_Entry("11999999999"),
            master=SimpleNamespace(usuario="tester"),
            on_save_callback=None,
            _normalizar_telefone_whatsapp=lambda valor: valor,
            atualizar_identificacao_documento=lambda _status: None,
            _gerar_pdf_orcamento_reprovado_automatico=lambda **_kwargs: None,
        )

    def _salvar_reprovado_fake(self, cursor):
        cursor.execute(
            "INSERT OR REPLACE INTO orcamentos_aguardo "
            "(id, cliente, telefone_cliente_whatsapp, status, dados_adicionais, status_entrega) "
            "VALUES (?, 'CLIENTE TESTE', '11999999999', 'REPROVADO', '{}', '')",
            (71,),
        )
        return {"status": "REPROVADO", "dados_adicionais": "{}", "manutencao_preventiva": {}}

    def _chamar_clicar_reprovado(self, fake):
        fake.salvar_documento = lambda status, cursor: self._salvar_reprovado_fake(cursor)
        with patch.object(tela_os.messagebox, "askyesno", return_value=True), patch.object(
            tela_os.messagebox, "showinfo"
        ), patch.object(tela_os.messagebox, "showerror"), patch.object(
            tela_os, "obter_status_anterior_os", return_value="AGUARDANDO"
        ), patch.object(
            tela_os, "enviar_registro_os_central_silencioso", return_value=None
        ):
            tela_os.FrmOS.clicar_reprovado(fake)

    def test_clicar_reprovado_inicia_contagem_idempotente(self):
        fake = self._fake_reprovacao()
        self._chamar_clicar_reprovado(fake)
        a = acomp.obter_acompanhamento_os(71)
        self.assertIsNotNone(a)
        self.assertEqual(a["origem_ciclo"], "ORCAMENTO_REPROVADO")
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=71 AND acao='REPROVACAO'"),
            1,
        )
        # Segunda reprovação sobre o mesmo id: não duplica o acompanhamento.
        self._chamar_clicar_reprovado(fake)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM acompanhamento_os WHERE os_id=71"), 1)
        self.assertEqual(
            self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=71 AND acao='ENTRADA_FISICA'"),
            1,
        )

    def test_clicar_reprovado_falha_no_gatilho_faz_rollback(self):
        fake = self._fake_reprovacao()
        fake.salvar_documento = lambda status, cursor: self._salvar_reprovado_fake(cursor)
        with patch.object(tela_os.messagebox, "askyesno", return_value=True), patch.object(
            tela_os.messagebox, "showinfo"
        ), patch.object(tela_os.messagebox, "showerror"), patch.object(
            tela_os, "obter_status_anterior_os", return_value="AGUARDANDO"
        ), patch.object(
            tela_os, "enviar_registro_os_central_silencioso", return_value=None
        ), patch.object(
            tela_os,
            "criar_acompanhamento_os_a_partir_orcamento",
            side_effect=RuntimeError("falha simulada no gatilho"),
        ), self.assertRaises(RuntimeError):
            tela_os.FrmOS.clicar_reprovado(fake)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM orcamentos_aguardo WHERE id=71"), 0)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM acompanhamento_os WHERE os_id=71"), 0)
        self.assertEqual(self._contar("SELECT COUNT(*) FROM historico_os WHERE os_id=71"), 0)

    def _fake_aprovacao(self):
        escolha = {"pagamentos": [("PIX", 100)], "operation_id": "op-6k"}
        return SimpleNamespace(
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
            on_save_callback=None,
        )

    def test_aprovar_os_encerra_ciclo_sem_iniciar_contagem(self):
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        acomp.criar_ou_obter_acompanhamento_orcamento(
            501, "01/12/2026", usuario="tester", cursor=cursor
        )
        self.conn.commit()

        fake = self._fake_aprovacao()

        def salvar_aprovado(**kwargs):
            kwargs["cursor"].execute(
                "INSERT OR REPLACE INTO orcamentos_aguardo "
                "(id, cliente, status, dados_adicionais) VALUES (501, 'CLIENTE TESTE', 'APROVADO', '{}')"
            )
            return {"status": "APROVADO", "dados_adicionais": "{}", "manutencao_preventiva": {}}

        fake.salvar_documento = salvar_aprovado
        with patch.object(tela_os, "obter_status_anterior_os", return_value="AGUARDANDO"), patch.object(
            tela_os, "calcular_saldo_pendente_por_recebimentos", return_value=100
        ), patch.object(tela_os.messagebox, "showerror"):
            tela_os.FrmOS.aprovar_os(fake, 100, "Cliente Teste")

        row = self.conn.execute(
            "SELECT situacao_ciclo FROM acompanhamento_orcamento WHERE orcamento_id=501"
        ).fetchone()
        self.assertEqual(row[0], "APROVADO")
        self.assertIsNone(acomp.obter_acompanhamento_os(501))
        self.assertEqual(acomp.obter_acompanhamentos_ativos(), [])

    def test_emissao_via_salvar_documento_nao_inicia_contagem(self):
        fake = SimpleNamespace(
            num_oc=73,
            os_equipamentos=[],
            _reabertura_em_andamento=False,
            txt_equip=_Entry(""),
            txt_cliente=_Entry("Cliente Teste"),
            txt_fone=_Entry("11999999999"),
            txt_end_cliente=_Entry("Rua X, 1"),
            master=SimpleNamespace(usuario="tester"),
            on_save_callback=None,
            _salvar_equipamento_ativo=lambda: None,
            _normalizar_telefone_whatsapp=lambda valor: valor,
            atualizar_identificacao_documento=lambda _status: None,
        )
        retornos = iter(
            [
                {"status": "AGUARDANDO ORÇAMENTO", "data": "10/12/2026"},
                {"status": "AGUARDANDO ORÇAMENTO", "data": "11/12/2026"},
            ]
        )
        with patch.object(tela_os, "salvar_os_completa", side_effect=lambda *_a, **_k: next(retornos)), \
            patch.object(tela_os.messagebox, "showerror"):
            tela_os.FrmOS.salvar_documento(fake, status="AGUARDANDO ORÇAMENTO")
            tela_os.FrmOS.salvar_documento(fake, status="AGUARDANDO ORÇAMENTO")

        row = self.conn.execute(
            "SELECT data_emissao_original FROM acompanhamento_orcamento WHERE orcamento_id=73"
        ).fetchone()
        self.assertEqual(row[0], "10/12/2026")
        self.assertIsNone(acomp.obter_acompanhamento_os(73))


class TestGuarda180(BaseAbandono6K):
    def _dossie_valido(self):
        caminho = os.path.join(self.tempdir.name, "dossie_guarda.pdf")
        with open(caminho, "wb") as fh:
            fh.write(b"%PDF-1.4 conteudo sintetico valido para a guarda")
        return caminho

    def test_antes_de_180_rejeitado_sem_encerrar(self):
        self._seed_os(81, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(81, "OS_FINALIZADA", "OS", dias=170)
        self.assertFalse(
            acomp.encerrar_acompanhamento_administrativo(
                81, destino_decisao="SUCATA", caminho_pdf_dossie=self._dossie_valido()
            )
        )
        a = acomp.obter_acompanhamento_os(81)
        self.assertIsNone(a["data_encerramento_administrativo"])

    def test_com_180_permitido(self):
        self._seed_os(81, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(81, "OS_FINALIZADA", "OS", dias=180)
        self.assertTrue(
            acomp.encerrar_acompanhamento_administrativo(
                81, destino_decisao="SUCATA", caminho_pdf_dossie=self._dossie_valido()
            )
        )
        a = acomp.obter_acompanhamento_os(81)
        self.assertTrue(a["data_encerramento_administrativo"])

    def test_prorrogacao_valida_pausa_contagem_e_bloqueia_180(self):
        self._seed_os(81, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(81, "OS_FINALIZADA", "OS", dias=170)
        prorrogacao_id = acomp.registrar_prorrogacao(
            os_id=81,
            contato_data_hora=datetime.now().astimezone().isoformat(),
            justificativa="Cliente pediu prazo",
            prazo_concedido_dias_corridos=30,
            responsavel="TESTE",
        )
        self.assertIsNotNone(prorrogacao_id)
        self.assertEqual(acomp.calcular_dias_efetivos(81), 170.0)
        self.assertIn(81, [x["os_id"] for x in acomp.obter_acompanhamentos_ativos()])
        self.assertFalse(
            acomp.encerrar_acompanhamento_administrativo(
                81, destino_decisao="SUCATA", caminho_pdf_dossie=self._dossie_valido()
            )
        )

    def test_entre_90_e_179_permanece_aguardando(self):
        self._seed_os(81, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(81, "OS_FINALIZADA", "OS", dias=120)
        self.assertIn(81, [x["os_id"] for x in acomp.obter_acompanhamentos_ativos()])
        self.assertEqual(acomp.etapa_atual(acomp.calcular_dias_efetivos(81)), "segunda")
        self.assertFalse(
            acomp.encerrar_acompanhamento_administrativo(
                81, destino_decisao="SUCATA", caminho_pdf_dossie=self._dossie_valido()
            )
        )

    def test_saida_posterior_bloqueia_destinacao(self):
        self._seed_os(81, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(81, "OS_FINALIZADA", "OS", dias=200)
        self.assertTrue(util_recibo.concluir_entrega_os((81,), pagamentos_entrega=[("PIX", 200)]))
        self.assertFalse(
            acomp.encerrar_acompanhamento_administrativo(
                81, destino_decisao="SUCATA", caminho_pdf_dossie=self._dossie_valido()
            )
        )
        a = acomp.obter_acompanhamento_os(81)
        self.assertIsNone(a["data_encerramento_administrativo"])
        self.assertEqual(a["situacao_custodia"], "saida_registrada")

    def test_encerramento_antecipado_autorizado_sem_guarda_180(self):
        self._seed_os(81, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(81, "OS_FINALIZADA", "OS", dias=30)
        self.assertIsNotNone(
            acomp.registrar_autorizacao_cliente(
                81, "Cliente Teste", "SUCATA", "autorizo a destinacao", "TESTE"
            )
        )
        self.assertTrue(
            acomp.encerrar_antecipado_por_autorizacao(
                os_id=81,
                destino_decisao="SUCATA",
                justificativa="Autorizacao expressa em homologacao 6k",
                responsavel="TESTE",
            )
        )


class TestComunicacaoDistinguida(BaseAbandono6K):
    def test_preparada_tentativa_confirmada_sao_resultados_distintos(self):
        self._seed_os(85, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(85, "OS_FINALIZADA", "OS", dias=95)
        hoje = datetime.now().astimezone().isoformat()
        periodo_id = acomp.abrir_periodo_ausencia(85, 90, 95.0, "TESTE")
        self.assertIsNotNone(periodo_id)

        notif_id = acomp.registrar_notificacao(
            85, "COMUNICACAO_90", "whatsapp", "11999990000", hoje,
            resultado=acomp.NOTIFICACAO_PLANEJADO, responsavel="TESTE", tentativa_numero=1,
        )
        self.assertIsNotNone(notif_id)
        acomp.atualizar_situacao_periodo(periodo_id, acomp.SITUACAO_COMUNICACAO_PREPARADA, "TESTE")
        notif = acomp.listar_notificacoes_abandono(85)[0]
        self.assertEqual(notif["resultado"], "planejado")

        self.assertTrue(acomp.atualizar_resultado_notificacao(notif_id, acomp.NOTIFICACAO_TENTATIVA))
        acomp.atualizar_situacao_periodo(periodo_id, acomp.SITUACAO_COMUNICACAO_TENTADA, "TESTE")
        notif = acomp.listar_notificacoes_abandono(85)[0]
        self.assertEqual(notif["resultado"], "tentativa")
        self.assertNotEqual(notif["resultado"], "enviado_confirmado")

        self.assertTrue(acomp.atualizar_resultado_notificacao(notif_id, acomp.NOTIFICACAO_ENVIADO))
        acomp.atualizar_situacao_periodo(periodo_id, acomp.SITUACAO_COMUNICACAO_CONFIRMADA, "TESTE")
        notif = acomp.listar_notificacoes_abandono(85)[0]
        self.assertEqual(notif["resultado"], "enviado_confirmado")


class TestDossie6K(BaseAbandono6K):
    def _registrar_anexo(self, os_id, caminho, tipo):
        anexo_id = acomp.registrar_anexo_abandono(os_id, caminho, tipo, "TESTE")
        self.assertIsNotNone(anexo_id)
        return anexo_id

    def test_dossie_rotulo_paginacao_continua_e_anexos(self):
        self._seed_os(81, "FINALIZADO", status_entrega="PENDENTE")
        self._iniciar_contagem(81, "OS_FINALIZADA", "OS", dias=190)

        caminho_pdf_anexo = self._pdf_sintetico("comprovante_anexo.pdf", paginas=2)
        self._registrar_anexo(81, caminho_pdf_anexo, "comprovante")

        caminho_txt = os.path.join(self.tempdir.name, "nota_anexo.txt")
        with open(caminho_txt, "w", encoding="utf-8") as fh:
            fh.write("linha txt anexo 6k\nsegunda linha do txt\n")
        self._registrar_anexo(81, caminho_txt, "documento")

        caminho_docx = os.path.join(self.tempdir.name, "planilha_anexo.docx")
        with open(caminho_docx, "wb") as fh:
            fh.write(b"PK\x03\x04 conteudo docx sintetico")
        self._registrar_anexo(81, caminho_docx, "documento")

        saida = os.path.join(self.tempdir.name, "pasta_cliente", "dossie_abandono_os_81.pdf")
        os.makedirs(os.path.dirname(saida), exist_ok=True)
        pdf_dossie.gerar_pdf_dossie_abandono(81, saida)
        self.assertTrue(os.path.getsize(saida) > 0)

        paginas = self._texto_paginas_pdf(saida)
        total = len(paginas)
        texto = "\n".join(paginas)
        self.assertIn("Disponibilidade para retirada", texto)
        self.assertNotIn("início da custódia", texto)
        self.assertIn("OFICINA TESTE", texto)
        self.assertIn("DOSSIÊ DE ABANDONO", texto)
        self.assertIn("linha txt anexo 6k", texto)
        self.assertIn("ANEXO PDF:", texto)
        self.assertIn("Pagina anexa 1 comprovante_anexo.pdf", texto)
        self.assertIn("Pagina anexa 2 comprovante_anexo.pdf", texto)
        self.assertIn("incorporado ao pdf - original preservado", texto.lower())
        self.assertIn("planilha_anexo.docx", texto)
        # Paginacao continua em TODAS as paginas, incluindo anexos incorporados.
        self.assertGreaterEqual(total, 5)
        for indice, texto_pagina in enumerate(paginas, start=1):
            self.assertIn(f"Página {indice} de {total}", texto_pagina)

    def test_dossie_anexo_pdf_corrompido_e_identificado(self):
        self._seed_os(82, "REPROVADO")
        self._iniciar_contagem(82, "ORCAMENTO_REPROVADO", "ORCAMENTO", dias=185)

        caminho_ruim = os.path.join(self.tempdir.name, "anexo_ruim.pdf")
        with open(caminho_ruim, "wb") as fh:
            fh.write(b"%PDF-lixo corrompido nao e um pdf valido")
        self._registrar_anexo(82, caminho_ruim, "documento")

        saida = os.path.join(self.tempdir.name, "dossie_82.pdf")
        pdf_dossie.gerar_pdf_dossie_abandono(82, saida)
        paginas = self._texto_paginas_pdf(saida)
        texto = "\n".join(paginas)
        self.assertIn("ANEXO NÃO INCORPORADO", texto)
        self.assertIn("anexo_ruim.pdf", texto)
        for indice, texto_pagina in enumerate(paginas, start=1):
            self.assertIn(f"Página {indice} de {len(paginas)}", texto_pagina)


class TestCardLegado6K(BaseAbandono6K):
    def _ids_card(self):
        dados = config.listar_os_rejeitados_abandono_dashboard()
        return {int(i["os_id"]): i for i in dados["itens_card"]}

    def test_referencia_real_e_coerencia_com_acompanhamento(self):
        agora = datetime.now()
        # 92: reprovado SEM acompanhamento; referencia = reprovação real (25d),
        # nunca a emissão antiga (01/01/2020).
        self._seed_os(92, "REPROVADO", data="01/01/2020")
        self._historico(92, "REPROVACAO", "REPROVADO", (agora - timedelta(days=25)).strftime("%Y-%m-%d %H:%M:%S"))
        # 93: reprovado sem evento real -> fora do card.
        self._seed_os(93, "REPROVADO", data="01/01/2020")
        # 94: abandono com finalização real de 200 dias.
        self._seed_os(94, "ABANDONO", data="01/01/2020",
                      data_finalizacao=(agora - timedelta(days=200)).strftime("%d/%m/%Y"))
        # 95: finalizado aguardando retirada NÃO entra no card legado.
        self._seed_os(95, "FINALIZADO", status_entrega="PENDENTE",
                      data_finalizacao=(agora - timedelta(days=200)).strftime("%d/%m/%Y"))
        # 96: reprovado com acompanhamento já encerrado por saída -> fora.
        self._seed_os(96, "REPROVADO", data="01/01/2020")
        self._historico(96, "REPROVACAO", "REPROVADO", (agora - timedelta(days=20)).strftime("%Y-%m-%d %H:%M:%S"))
        self._iniciar_contagem(96, "ORCAMENTO_REPROVADO", "ORCAMENTO", dias=20)
        acomp.registrar_saida_custodia(96, usuario="TESTE")
        # 97: devolvida explicitamente fora.
        self._seed_os(97, "REPROVADO", status_entrega="DEVOLVIDA", data="01/01/2020")
        self._historico(97, "REPROVACAO", "REPROVADO", (agora - timedelta(days=20)).strftime("%Y-%m-%d %H:%M:%S"))

        itens = self._ids_card()
        self.assertIn(92, itens)
        self.assertGreaterEqual(int(itens[92]["dias"]), 24)
        self.assertLessEqual(int(itens[92]["dias"]), 26)
        self.assertNotIn(93, itens)
        self.assertIn(94, itens)
        self.assertGreaterEqual(int(itens[94]["dias"]), 199)
        self.assertNotIn(95, itens)
        self.assertNotIn(96, itens)
        self.assertNotIn(97, itens)


class TestFontesEstaticas6K(unittest.TestCase):
    def _ler(self, nome):
        raiz = Path(__file__).resolve().parent.parent
        return (raiz / nome).read_text(encoding="utf-8", errors="replace")

    def test_gestao_finalizado_tem_gatilho_mesma_tx(self):
        fonte = inspect.getsource(gestao_os.FrmGestaoOrcamentos.alterar_status_orcamento)
        idx_gatilho = fonte.find('origem_ciclo="OS_FINALIZADA"')
        self.assertGreater(idx_gatilho, -1)
        self.assertIn("cursor=cursor", fonte[idx_gatilho:])
        self.assertIn('"ENTREGUE"', fonte)
        self.assertIn('"DEVOLVIDA"', fonte)
        idx_commit = fonte.find("conn.commit()", idx_gatilho)
        self.assertGreater(idx_commit, idx_gatilho)

    def test_tela_os_gatilhos(self):
        fonte_reprovado = inspect.getsource(tela_os.FrmOS.clicar_reprovado)
        self.assertIn('origem_ciclo="ORCAMENTO_REPROVADO"', fonte_reprovado)
        self.assertIn("cursor=cursor", fonte_reprovado)
        fonte_aprovar = inspect.getsource(tela_os.FrmOS.aprovar_os)
        self.assertIn("encerrar_ciclo_orcamento_service", fonte_aprovar)
        self.assertIn('situacao="APROVADO"', fonte_aprovar)

    def test_menu_abandono_cinco_acoes_e_fluxo_pasta(self):
        texto = self._ler("menu.py")
        inicio = texto.find("def abrir_abandono")
        fim = texto.find("def abrir_logistica", inicio)
        recorte = texto[inicio:fim]
        self.assertGreater(inicio, -1)
        self.assertGreater(fim, inicio)
        for rotulo in (
            "Preparar Comunicação",
            "Registrar Destinação",
            "Registrar Resposta do Cliente",
            "Prorrogar Prazo",
            "Adicionar Documento",
        ):
            self.assertIn(rotulo, recorte)
        self.assertIn("filedialog.askdirectory", recorte)
        self.assertIn("encerrar_acompanhamento_administrativo", recorte)
        self.assertNotIn("tempfile.gettempdir()", recorte)
        self.assertIn("os_id_inicial=os_id_sel", texto)

    def test_historico_cliente_duplo_clique_dossie(self):
        texto = self._ler("clientes.py")
        self.assertIn('self.tree_historico.bind("<Double-1>", self._abrir_detalhes_os_do_historico)', texto)
        self.assertIn("def _abrir_detalhes_os_do_historico", texto)
        self.assertIn("def abrir_dossie_historico", texto)


if __name__ == "__main__":
    unittest.main()
