# -*- coding: utf-8 -*-
"""Fase 6M: retomada automática de prorrogação vencida, i18n pt_BR/en_US/es_UY
da tela de Abandono e do histórico do cliente e dossiê PDF traduzido.

Banco sintético isolado em memória; nenhum dado real é tocado, nenhuma
migração roda em banco real e o `pdv.py` não é alterado.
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

import core.acompanhamento_os_service as acomp
import core.i18n as i18n
import core.os_repository as os_repository
import core.pdf_dossie_abandono as pdf_dossie

RAIZ = Path(__file__).resolve().parent.parent
LOCALES = ("pt_BR", "en_US", "es_UY")


def _carregar_locale(locale):
    return json.loads((RAIZ / "locales" / f"{locale}.json").read_text(encoding="utf-8"))


class BaseAbandono6M(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(
            """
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
        for alvo in (acomp, os_repository, pdf_dossie):
            patcher = patch.object(alvo, "get_db_connection", self.conexao_teste)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher_anexos = patch.object(
            acomp, "_obter_anexo_dir", lambda: os.path.join(self.tempdir.name, "anexos")
        )
        patcher_anexos.start()
        self.addCleanup(patcher_anexos.stop)
        os.makedirs(os.path.join(self.tempdir.name, "anexos"), exist_ok=True)
        # Restaura o locale global ao fim de cada teste (set_locale é global).
        self._locale_anterior = i18n.get_current_locale()
        self.addCleanup(i18n.set_locale, self._locale_anterior)

    @contextmanager
    def conexao_teste(self):
        try:
            yield self.conn
        except Exception:
            self.conn.rollback()
            raise

    def _seed_os(self, os_id, status="FINALIZADO", status_entrega="PENDENTE"):
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, itens_detalhes, data, status,
                 status_entrega, data_finalizacao, data_entrega, dados_adicionais)
            VALUES (?, 'Cliente Teste', '11999990000', 'Carretilha Teste',
                    'Revisao completa', 350, 150, 200, '[]', '01/10/2026',
                    ?, ?, '', '', '{}')
            """,
            (os_id, status, status_entrega),
        )
        self.conn.commit()

    def _contar(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()[0]

    def _iniciar_contagem(self, os_id, dias):
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        acomp_id = acomp.criar_acompanhamento_os_a_partir_orcamento(
            os_id=int(os_id),
            cliente="Cliente Teste",
            telefone="11999990000",
            origem_ciclo="OS_FINALIZADA",
            orcamento_id=int(os_id),
            documento_tipo="OS",
            usuario="TESTE",
            cursor=cursor,
        )
        self.conn.commit()
        self.assertIsNotNone(acomp_id)
        self.conn.execute(
            "UPDATE acompanhamento_os SET dias_efetivos_acumulados=?, "
            "marco_inicio_ultimo_periodo=NULL WHERE os_id=?",
            (float(dias), int(os_id)),
        )
        self.conn.commit()
        return acomp_id

    def _prorrogacao_vencida(self, os_id, dias_acumulados=170, dias_desde_fim=5):
        """Prorrogação ativa vencida há `dias_desde_fim` dias, não retomada."""
        self._seed_os(os_id)
        self._iniciar_contagem(os_id, dias_acumulados)
        prorrogacao_id = acomp.registrar_prorrogacao(
            os_id=os_id,
            contato_data_hora=datetime.now().astimezone().isoformat(),
            justificativa="Cliente pediu prazo",
            prazo_concedido_dias_corridos=10,
            responsavel="TESTE",
        )
        self.assertIsNotNone(prorrogacao_id)
        fim_pausa = datetime.now().astimezone() - timedelta(days=dias_desde_fim)
        self.conn.execute(
            "UPDATE prorrogacao_os SET data_fim_pausa=?, data_limite=? WHERE id=?",
            (acomp._iso(fim_pausa), acomp._iso(fim_pausa), prorrogacao_id),
        )
        self.conn.commit()
        return prorrogacao_id, fim_pausa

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

        return [(p.extract_text() or "") for p in PdfReader(str(caminho)).pages]


class TestRetomadaProrrogacao6M(BaseAbandono6M):
    def test_retomada_em_data_fim_pausa_via_calcular_idempotente(self):
        prorrogacao_id, fim_pausa = self._prorrogacao_vencida(91, dias_acumulados=170, dias_desde_fim=5)
        # Ainda não retomada antes de qualquer leitura oficial.
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "ativa",
        )

        dias = acomp.calcular_dias_efetivos(91)
        # 170 acumulados + 5 dias corridos entre o fim da pausa e agora.
        self.assertTrue(174.9 < dias < 175.1, dias)

        row = self.conn.execute(
            "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
        ).fetchone()
        self.assertEqual(row[0], acomp.PRORROGACAO_VENCIDA)
        acomp_row = self.conn.execute(
            "SELECT dias_efetivos_acumulados, marco_inicio_ultimo_periodo "
            "FROM acompanhamento_os WHERE os_id=91"
        ).fetchone()
        self.assertEqual(float(acomp_row[0]), 170.0)
        marco = acomp._parse_iso(acomp_row[1])
        self.assertIsNotNone(marco)
        self.assertLess(abs((marco - fim_pausa).total_seconds()), 2)
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=91 AND acao='PRORROGACAO_VENCIDA'"
            ),
            1,
        )

        # Idempotente: recálculo não duplica histórico nem move o marco.
        dias2 = acomp.calcular_dias_efetivos(91)
        self.assertTrue(174.9 < dias2 < 175.1, dias2)
        self.assertEqual(
            self._contar(
                "SELECT COUNT(*) FROM historico_os WHERE os_id=91 AND acao='PRORROGACAO_VENCIDA'"
            ),
            1,
        )
        marco2 = self.conn.execute(
            "SELECT marco_inicio_ultimo_periodo FROM acompanhamento_os WHERE os_id=91"
        ).fetchone()[0]
        self.assertEqual(marco2, acomp_row[1])

    def test_retomada_via_obter_e_listar_ativos(self):
        pid92, fim92 = self._prorrogacao_vencida(92, dias_acumulados=170, dias_desde_fim=3)
        pid93, _fim93 = self._prorrogacao_vencida(93, dias_acumulados=100, dias_desde_fim=2)

        a92 = acomp.obter_acompanhamento_os(92)
        self.assertIsNotNone(a92)
        self.assertLess(
            abs((acomp._parse_iso(a92["marco_inicio_ultimo_periodo"]) - fim92).total_seconds()), 2
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (pid92,)
            ).fetchone()[0],
            "vencida",
        )

        ativos = {int(x["os_id"]) for x in acomp.obter_acompanhamentos_ativos()}
        self.assertIn(92, ativos)
        self.assertIn(93, ativos)
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (pid93,)
            ).fetchone()[0],
            "vencida",
        )

    def test_prorrogacao_nao_vencida_nao_retoma_e_trava_contagem(self):
        self._seed_os(94)
        self._iniciar_contagem(94, 170)
        prorrogacao_id = acomp.registrar_prorrogacao(
            os_id=94,
            contato_data_hora=datetime.now().astimezone().isoformat(),
            justificativa="Cliente pediu prazo",
            prazo_concedido_dias_corridos=30,
            responsavel="TESTE",
        )
        self.assertIsNotNone(prorrogacao_id)
        self.assertEqual(acomp.calcular_dias_efetivos(94), 170.0)
        self.assertEqual(
            acomp.calcular_dias_efetivos_em(94, datetime.now().astimezone()), 170.0
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "ativa",
        )
        self.assertIsNone(
            self.conn.execute(
                "SELECT marco_inicio_ultimo_periodo FROM acompanhamento_os WHERE os_id=94"
            ).fetchone()[0]
        )

    def test_retomada_historica_derivada_sem_materializar(self):
        prorrogacao_id, fim_pausa = self._prorrogacao_vencida(
            95, dias_acumulados=170, dias_desde_fim=5
        )
        instante = fim_pausa + timedelta(days=2)
        dias = acomp.calcular_dias_efetivos_em(95, instante)
        self.assertTrue(171.9 < dias < 172.1, dias)
        # Derivação histórica é leitura: não materializa o encerramento.
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "ativa",
        )

    def test_encerrar_manual_preserva_marco_no_agora(self):
        self._seed_os(96)
        self._iniciar_contagem(96, 170)
        prorrogacao_id = acomp.registrar_prorrogacao(
            os_id=96,
            contato_data_hora=datetime.now().astimezone().isoformat(),
            justificativa="Cliente pediu prazo",
            prazo_concedido_dias_corridos=30,
            responsavel="TESTE",
        )
        self.assertIsNotNone(prorrogacao_id)
        antes = datetime.now().astimezone()
        self.assertTrue(acomp.encerrar_prorrogacao(prorrogacao_id, usuario="TESTE"))
        depois = datetime.now().astimezone()
        marco = acomp._parse_iso(
            self.conn.execute(
                "SELECT marco_inicio_ultimo_periodo FROM acompanhamento_os WHERE os_id=96"
            ).fetchone()[0]
        )
        self.assertIsNotNone(marco)
        self.assertLessEqual(antes, marco)
        self.assertLessEqual(marco, depois)
        self.assertEqual(
            self.conn.execute(
                "SELECT situacao FROM prorrogacao_os WHERE id=?", (prorrogacao_id,)
            ).fetchone()[0],
            "vencida",
        )


class TestI18nAbandono6M(unittest.TestCase):
    def setUp(self):
        self._locale_anterior = i18n.get_current_locale()
        self.addCleanup(i18n.set_locale, self._locale_anterior)

    def test_paridade_locale_e_chaves_abandono(self):
        dados = {loc: _carregar_locale(loc) for loc in LOCALES}
        chaves_pt = set(dados["pt_BR"])
        for loc in LOCALES:
            self.assertEqual(set(dados[loc]), chaves_pt, loc)
        for loc in LOCALES:
            for chave, valor in dados[loc].items():
                if chave.startswith(("abandono_", "cliente_historico_dossie")):
                    self.assertTrue(str(valor).strip(), f"{loc}:{chave}")
            self.assertEqual(
                len([k for k in dados[loc] if k.startswith("abandono_")]), 71, loc
            )
            self.assertEqual(
                len([k for k in dados[loc] if k.startswith("cliente_historico_dossie")]), 3, loc
            )
        self.assertEqual(dados["pt_BR"]["ui_rejeitados_abandono"], "Rejeitados/Abandono")
        self.assertEqual(dados["en_US"]["ui_rejeitados_abandono"], "Rejected/Abandoned")
        self.assertEqual(dados["es_UY"]["ui_rejeitados_abandono"], "Rechazados/Abandono")

    def test_placeholders_paritarios(self):
        dados = {loc: _carregar_locale(loc) for loc in LOCALES}
        for chave in dados["pt_BR"]:
            if not chave.startswith(("abandono_", "cliente_historico_dossie")):
                continue
            esperado = set(re.findall(r"\{(\w+)\}", dados["pt_BR"][chave]))
            for loc in ("en_US", "es_UY"):
                self.assertEqual(
                    set(re.findall(r"\{(\w+)\}", dados[loc][chave])), esperado, f"{loc}:{chave}"
                )

    def test_normalizar_locale_prefixos(self):
        casos = {
            "pt_BR": "pt_BR", "pt-BR": "pt_BR", "PT": "pt_BR", "pt": "pt_BR",
            "en_US": "en_US", "en-US": "en_US", "en": "en_US", "en-GB": "en_US",
            "es_UY": "es_UY", "es-419": "es_UY", "es_ES": "es_UY", "es": "es_UY",
            "fr_FR": "", "": "", None: "",
        }
        for entrada, esperado in casos.items():
            self.assertEqual(i18n._normalizar_locale(entrada), esperado, repr(entrada))

    def test_chaves_usadas_por_menu_e_clientes_existem_nos_3_locales(self):
        dados = {loc: _carregar_locale(loc) for loc in LOCALES}
        menu = (RAIZ / "menu.py").read_text(encoding="utf-8")
        inicio = menu.find("def abrir_abandono")
        fim = menu.find("def abrir_logistica", inicio)
        recorte = menu[inicio:fim]
        self.assertGreater(inicio, -1)
        self.assertGreater(fim, inicio)
        chaves_menu = set(re.findall(r"""t\(\s*["'](abandono_[a-z0-9_]+)["']""", recorte))
        self.assertTrue(chaves_menu)
        for chave_botoes in (
            "abandono_btn_preparar_comunicacao",
            "abandono_btn_registrar_destinacao",
            "abandono_btn_registrar_resposta",
            "abandono_btn_prorrogar_prazo",
            "abandono_btn_adicionar_documento",
        ):
            self.assertIn(chave_botoes, chaves_menu)
        clientes = (RAIZ / "clientes.py").read_text(encoding="utf-8")
        chaves_clientes = set(re.findall(r"(cliente_historico_dossie_[a-z_]+)", clientes))
        self.assertEqual(
            chaves_clientes,
            {
                "cliente_historico_dossie_sem_pdf",
                "cliente_historico_dossie_sem_dossie",
                "cliente_historico_dossie_erro",
            },
        )
        for loc in LOCALES:
            for chave in chaves_menu | chaves_clientes:
                self.assertTrue(dados[loc].get(chave), f"{loc}:{chave}")

    def test_formatacao_e_locale_atual(self):
        for loc in LOCALES:
            i18n.set_locale(loc)
            self.assertEqual(i18n.get_current_locale(), loc)
            msg = i18n.t("abandono_whatsapp_mensagem").format(
                cliente="Ana", os_id=42, dias=100
            )
            self.assertIn("42", msg)
            self.assertIn("Ana", msg)
            self.assertIn("100", msg)
            self.assertEqual(
                i18n.t("abandono_marco_item").format(tipo="ALERTA", dias=90).count("90"), 1
            )
            self.assertIn(
                "42",
                i18n.t("cliente_historico_dossie_sem_pdf").format(os_id=42),
            )


class TestPdfDossieI18n6M(BaseAbandono6M):
    def _gerar(self, os_id, nome, idioma=None, **kwargs):
        saida = os.path.join(self.tempdir.name, nome)
        pdf_dossie.gerar_pdf_dossie_abandono(os_id, saida, idioma=idioma, **kwargs)
        self.assertTrue(os.path.getsize(saida) > 0)
        paginas = self._texto_paginas_pdf(saida)
        return paginas, "\n".join(paginas)

    def _preparar(self, os_id):
        self._seed_os(os_id)
        self._iniciar_contagem(os_id, 190)
        caminho_pdf_anexo = self._pdf_sintetico(f"anexo_{os_id}.pdf", paginas=1)
        self.assertIsNotNone(
            acomp.registrar_anexo_abandono(os_id, caminho_pdf_anexo, "comprovante", "TESTE")
        )

    def test_textos_dossie_paridade_e_placeholders(self):
        textos = pdf_dossie._TEXTOS_DOSSIE
        self.assertEqual(set(textos), set(LOCALES))
        chaves_pt = set(textos["pt_BR"])
        for loc in LOCALES:
            self.assertEqual(set(textos[loc]), chaves_pt, loc)
            for chave, valor in textos[loc].items():
                self.assertTrue(str(valor).strip(), f"{loc}:{chave}")
                self.assertEqual(
                    set(re.findall(r"\{(\w+)\}", valor)),
                    set(re.findall(r"\{(\w+)\}", textos["pt_BR"][chave])),
                    f"{loc}:{chave}",
                )

    def test_dossie_pt_br(self):
        self._preparar(101)
        paginas, texto = self._gerar(101, "dossie_pt.pdf", idioma="pt_BR")
        self.assertIn("DOSSIÊ DE ABANDONO", texto)
        self.assertIn("DOSSIÊ DE ACOMPANHAMENTO — ABANDONO", texto)
        self.assertIn("ORDEM DE SERVIÇO", texto)
        self.assertIn("Disponibilidade para retirada", texto)
        self.assertIn("VALOR TOTAL DA O.S.: R$ 350.00", texto)
        self.assertIn("ANEXO PDF:", texto)
        self.assertIn("Cliente Teste", texto)  # dado original preservado
        for indice, texto_pagina in enumerate(paginas, start=1):
            self.assertIn(f"Página {indice} de {len(paginas)}", texto_pagina)

    def test_dossie_en_us(self):
        self._preparar(102)
        paginas, texto = self._gerar(
            102, "dossie_en.pdf", idioma="en_US",
            encerramento_antecipado=True, destino_decisao="SUCATA",
            data_encerramento="10/12/2026 10:00", justificativa="autorizacao expressa",
            autorizacao_data_hora="10/12/2026 09:00", autorizacao_responsavel="CLIENTE",
        )
        self.assertIn("ABANDONMENT DOSSIER", texto)
        self.assertIn("ABANDONMENT TRACKING DOSSIER", texto)
        self.assertIn("WORK ORDER", texto)
        self.assertIn("Available for pickup", texto)
        self.assertIn("TOTAL W.O. VALUE: BRL 350.00", texto)
        self.assertIn("EARLY CLOSURE", texto)
        self.assertIn("PDF ATTACHMENT:", texto)
        self.assertIn("Cliente Teste", texto)
        self.assertNotIn("DOSSIÊ DE ABANDONO", texto)
        self.assertNotIn("Página 1 de", texto)
        for indice, texto_pagina in enumerate(paginas, start=1):
            self.assertIn(f"Page {indice} of {len(paginas)}", texto_pagina)

    def test_dossie_es_uy(self):
        self._preparar(103)
        paginas, texto = self._gerar(103, "dossie_es.pdf", idioma="es_UY")
        self.assertIn("EXPEDIENTE DE ABANDONO", texto)
        self.assertIn("ORDEN DE SERVICIO", texto)
        self.assertIn("Disponible para retiro", texto)
        self.assertIn("SEÑA: BRL 150.00", texto)
        self.assertIn("ADJUNTO PDF:", texto)
        self.assertNotIn("DOSSIÊ DE ABANDONO", texto)
        for indice, texto_pagina in enumerate(paginas, start=1):
            self.assertIn(f"Página {indice} de {len(paginas)}", texto_pagina)

    def test_dossie_idioma_alias_e_locale_atual(self):
        self._preparar(104)
        _pag, texto_es419 = self._gerar(104, "dossie_es419.pdf", idioma="es-419")
        self.assertIn("EXPEDIENTE DE ABANDONO", texto_es419)
        _pag, texto_en_curto = self._gerar(104, "dossie_en_curto.pdf", idioma="en")
        self.assertIn("ABANDONMENT DOSSIER", texto_en_curto)

        i18n.set_locale("en_US")
        try:
            _pag, texto_atual = self._gerar(104, "dossie_locale_atual.pdf")
        finally:
            pass
        self.assertIn("ABANDONMENT DOSSIER", texto_atual)


if __name__ == "__main__":
    unittest.main()
