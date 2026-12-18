# -*- coding: utf-8 -*-
"""Testes 6F: conteudo financeiro/aprovacao efetivamente impresso no PDF da O.S."""

import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

from pypdf import PdfReader

import tela_os
from core.financeiro.calculos import OSCalculator, formatar_monetario


def _texto_pdf(caminho):
    bruto = "\n".join(p.extract_text() or "" for p in PdfReader(str(caminho)).pages)
    return re.sub(r"\s+", " ", bruto)


class TestPdfOs6F(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.conn = sqlite3.connect(
            str(Path(self.tempdir.name) / "os6f.db"), isolation_level=None
        )
        self.addCleanup(self.conn.close)
        self.conn.executescript(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
                valor_total REAL, sinal REAL, saldo REAL, status TEXT, data TEXT,
                itens_detalhes TEXT, dados_adicionais TEXT, status_entrega TEXT,
                data_finalizacao TEXT, data_entrega TEXT, manutencao_preventiva TEXT
            );
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
            );
            CREATE TABLE historico_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER, status_anterior TEXT,
                status_novo TEXT, acao TEXT, usuario TEXT, data_hora TEXT,
                detalhes TEXT, dados_adicionais TEXT, manutencao_preventiva TEXT,
                documento_tipo TEXT
            );
            CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);
            """
        )

    @contextmanager
    def conexao(self):
        yield self.conn

    def _seed_os(self, os_id, sinal, saldo, forma):
        self.conn.execute(
            "INSERT INTO orcamentos_aguardo"
            " (id, cliente, valor_total, sinal, saldo, status, status_entrega, dados_adicionais)"
            " VALUES (?, 'CLIENTE 6F', 350, ?, ?, 'APROVADO', 'PENDENTE', ?)",
            (
                os_id,
                sinal,
                saldo,
                json.dumps({"forma_de_pagamento": forma, "metodo_pagamento": "MISTO"}),
            ),
        )

    def _add_fluxo(self, os_id, metodo, valor, prefixo="O.S."):
        self.conn.execute(
            "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)"
            " VALUES ('10/12/2026', ?, 'ENTRADA', ?, 'ORDEM DE SERVICO', ?)",
            (f"{prefixo} {os_id} - CLIENTE 6F [APROVACAO] [{metodo}]", valor, metodo),
        )

    def _add_aprovacao(self, os_id, canal="whatsapp", tipo="6_meses", meses=None,
                       data_hora="2026-12-10 11:14:45"):
        mp = {
            "aprovacao": {"data_hora": data_hora, "canal": canal},
            "manutencao": {
                "tipo_intervalo": tipo, "meses": meses,
                "data_hora_finalizacao": None, "proxima_revisao": None,
            },
        }
        self.conn.execute(
            "INSERT INTO historico_os"
            " (os_id, status_novo, acao, data_hora, detalhes, manutencao_preventiva)"
            " VALUES (?, 'APROVADO', 'APROVACAO', ?, ?, ?)",
            (os_id, data_hora, "aprovacao teste", json.dumps(mp, ensure_ascii=False)),
        )

    def _fake(self, os_id, sinal_manual_val=0.0):
        fake = SimpleNamespace(
            num_oc=os_id,
            tipo_documento="ORDEM DE SERVIÇO",
            logo_oficina="",
            logo_patrocinador="",
            nome_oficina="OFICINA",
            telefone_oficina="1123030407",
            endereco_oficina="ENDERECO",
            os_equipamentos=[
                {
                    "equipamento": "CARRETILHA",
                    "defeito": "REVISAO",
                    "itens": [["Servico", "1", "350", "350", "ATIVO"]],
                    "prazo": "7 dias",
                    "obs": "",
                }
            ],
            sinal_manual_val=sinal_manual_val,
            _salvar_equipamento_ativo=lambda: None,
            txt_cliente=SimpleNamespace(get=lambda *a, **k: "CLIENTE 6F"),
            txt_fone=SimpleNamespace(get=lambda *a, **k: "11999999999"),
            txt_end_cliente=SimpleNamespace(get=lambda *a, **k: "ENDERECO"),
            txt_equip=SimpleNamespace(get=lambda *a, **k: "CARRETILHA"),
            txt_defeito=SimpleNamespace(get=lambda *a, **k: "REVISAO"),
            txt_obs=SimpleNamespace(get=lambda *a, **k: ""),
            txt_prazo=SimpleNamespace(get=lambda *a, **k: "7 dias"),
            ent_opcional=SimpleNamespace(get=lambda *a, **k: "0"),
            ent_frete=SimpleNamespace(get=lambda *a, **k: "0"),
            ent_desc=SimpleNamespace(get=lambda *a, **k: "0"),
            check_capa=SimpleNamespace(get=lambda *a, **k: "NÃO"),
            check_linha=SimpleNamespace(get=lambda *a, **k: "NÃO"),
            check_manivela=SimpleNamespace(get=lambda *a, **k: "SIM"),
            check_caixa=SimpleNamespace(get=lambda *a, **k: "NÃO"),
            var_pagamento=SimpleNamespace(get=lambda: "manual", set=lambda _v: None),
            _parse_valor=lambda v, default=0.0: OSCalculator.parse_monetario(v, default=default),
            _normalizar_status_item=lambda s: str(s or "ATIVO").upper(),
        )
        fake._normalizar_forma_pagamento = MethodType(
            tela_os.FrmOS._normalizar_forma_pagamento, fake
        )
        return fake

    def _gerar(self, fake, forma, dados_os=None, nome="saida.pdf"):
        caminho = Path(self.tempdir.name) / nome
        with patch.object(tela_os, "get_db_connection", self.conexao):
            tela_os.FrmOS.gerar_pdf_fiel(
                fake,
                str(caminho),
                tipo_documento="ORDEM DE SERVIÇO",
                condicao_pagamento=forma,
                dados_os=dados_os,
            )
        return _texto_pdf(caminho)

    def test_parcial_manual_discrimina_formas_e_aprovacao_mp(self):
        self._seed_os(701, 150.0, 200.0, "manual")
        self._add_fluxo(701, "PIX", 50.0)
        self._add_fluxo(701, "CARTÃO", 100.0, prefixo="SINAL O.S.")
        self._add_aprovacao(701)

        texto = self._gerar(self._fake(701), "manual")

        self.assertIn(f"PIX: {formatar_monetario(50.0)}", texto)
        self.assertIn(f"CARTÃO: {formatar_monetario(100.0)}", texto)
        self.assertIn(f"TOTAL RECEBIDO: {formatar_monetario(150.0)}", texto)
        self.assertIn(f"SINAL RECEBIDO: {formatar_monetario(150.0)}", texto)
        self.assertIn(f"SALDO RESTANTE: {formatar_monetario(200.0)}", texto)
        self.assertNotIn(formatar_monetario(175.0), texto)
        self.assertNotIn("STATUS: PAGO", texto)
        self.assertIn("APROVAÇÃO DO CLIENTE: 10/12/2026 11:14:45", texto)
        self.assertIn("CANAL DA APROVAÇÃO: WhatsApp", texto)
        self.assertIn("MANUTENÇÃO PREVENTIVA RECOMENDADA:", texto)
        self.assertIn("Revisão recomendada em 6 meses", texto)
        self.assertIn("PRAZO:", texto)
        self.assertIn("TERMO DE GARANTIA", texto)

    def test_segundo_recebimento_quita_e_marca_pago(self):
        self._seed_os(701, 350.0, 0.0, "manual")
        self._add_fluxo(701, "PIX", 50.0)
        self._add_fluxo(701, "CARTÃO", 100.0)
        self._add_fluxo(701, "PIX", 200.0, prefixo="SINAL O.S.")
        self._add_aprovacao(701, canal="telefone", tipo="12_meses")

        texto = self._gerar(self._fake(701), "manual")

        # PIX agrupado das duas operacoes: 50 + 200.
        self.assertIn(f"PIX: {formatar_monetario(250.0)}", texto)
        self.assertIn(f"CARTÃO: {formatar_monetario(100.0)}", texto)
        self.assertIn(f"TOTAL RECEBIDO: {formatar_monetario(350.0)}", texto)
        self.assertIn(f"SINAL RECEBIDO: {formatar_monetario(350.0)}", texto)
        self.assertIn(f"SALDO RESTANTE: {formatar_monetario(0.0)}", texto)
        self.assertIn("STATUS: PAGO", texto)
        self.assertIn("CANAL DA APROVAÇÃO: Telefone", texto)
        self.assertIn("Revisão recomendada em 12 meses", texto)

    def test_reaberta_recupera_persistido_sem_duplicar(self):
        self._seed_os(701, 150.0, 200.0, "manual")
        self._add_fluxo(701, "PIX", 50.0)
        self._add_fluxo(701, "DINHEIRO", 100.0)
        self._add_aprovacao(701)

        antes = self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0]
        # Sem dados_os e sem _ultimos_dados_salvos: leitura do banco.
        texto = self._gerar(self._fake(701), "manual")
        depois = self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0]

        self.assertEqual(antes, depois)
        self.assertIn(f"DINHEIRO: {formatar_monetario(100.0)}", texto)
        self.assertIn(f"SINAL RECEBIDO: {formatar_monetario(150.0)}", texto)
        self.assertIn(f"SALDO RESTANTE: {formatar_monetario(200.0)}", texto)

    def test_formas_historicas_50_e_100(self):
        self._seed_os(702, 175.0, 175.0, "50%_sinal")
        self._add_fluxo(702, "PIX", 175.0)
        self._add_aprovacao(702, canal="whatsapp", tipo="3_meses")
        texto50 = self._gerar(self._fake(702), "50%_sinal", nome="os50.pdf")
        self.assertIn(f"SINAL RECEBIDO: {formatar_monetario(175.0)}", texto50)
        self.assertIn(f"SALDO RESTANTE: {formatar_monetario(175.0)}", texto50)
        self.assertIn("Revisão recomendada em 3 meses", texto50)

        self._seed_os(703, 350.0, 0.0, "100%_total")
        self._add_fluxo(703, "PIX", 350.0)
        texto100 = self._gerar(self._fake(703), "100%_total", nome="os100.pdf")
        self.assertIn(f"VALOR TOTAL: {formatar_monetario(350.0)}", texto100)
        self.assertIn("STATUS: PAGO", texto100)
        self.assertIn(f"PIX: {formatar_monetario(350.0)}", texto100)
        self.assertIn(f"TOTAL RECEBIDO: {formatar_monetario(350.0)}", texto100)

    def test_pagamento_total_na_entrega(self):
        self._seed_os(704, 0.0, 350.0, "100%_entrega")
        texto = self._gerar(self._fake(704), "100%_entrega")
        self.assertIn("PAGAMENTO TOTAL NA ENTREGA", texto)
        self.assertNotIn("TOTAL RECEBIDO", texto)
        self.assertNotIn("SINAL RECEBIDO", texto)
        self.assertNotIn("STATUS: PAGO", texto)

    def test_sem_recomendacao_preserva_aprovacao_sem_mp(self):
        self._seed_os(705, 150.0, 200.0, "manual")
        self._add_fluxo(705, "PIX", 150.0)
        self._add_aprovacao(
            705, canal="presencial", tipo="sem_recomendacao",
            data_hora="2026-12-09 09:30:00",
        )
        texto = self._gerar(self._fake(705), "manual")
        self.assertIn("APROVAÇÃO DO CLIENTE: 09/12/2026 09:30:00", texto)
        self.assertIn("CANAL DA APROVAÇÃO: Presencialmente", texto)
        self.assertNotIn("MANUTENÇÃO PREVENTIVA RECOMENDADA", texto)

    def test_dados_os_payload_quando_sem_linha_no_banco(self):
        self._add_fluxo(799, "PIX", 50.0)
        self._add_fluxo(799, "CARTÃO", 100.0)
        payload = {"sinal": 150.0, "saldo": 200.0, "metodo_pagamento": "MISTO"}
        texto = self._gerar(self._fake(799), "manual", dados_os=payload)
        self.assertIn(f"SINAL RECEBIDO: {formatar_monetario(150.0)}", texto)
        self.assertIn(f"SALDO RESTANTE: {formatar_monetario(200.0)}", texto)

    def test_banco_persistido_prevalece_sobre_payload_da_operacao(self):
        # Payload da 2a operacao sinal=200, mas o persistido acumulado e 350.
        self._seed_os(706, 350.0, 0.0, "manual")
        self._add_fluxo(706, "PIX", 350.0)
        payload = {"sinal": 200.0, "saldo": 150.0}
        texto = self._gerar(self._fake(706), "manual", dados_os=payload)
        self.assertIn(f"SINAL RECEBIDO: {formatar_monetario(350.0)}", texto)
        self.assertIn(f"SALDO RESTANTE: {formatar_monetario(0.0)}", texto)
        self.assertIn("STATUS: PAGO", texto)

    def test_encadeamento_dados_os_ate_gerar_pdf_fiel(self):
        capturado = {}
        fake = self._fake(707)
        fake.update_idletasks = lambda: None
        fake.focus_force = lambda: None
        fake.attributes = lambda *_a, **_k: None
        fake.gerar_pdf_fiel = lambda caminho, **kw: capturado.update(kw)
        sentinela = {"sinal": 150.0}
        caminho = str(Path(self.tempdir.name) / "encadeado.pdf")
        with patch.object(
            tela_os.filedialog, "asksaveasfilename", lambda **_k: caminho
        ), patch.object(
            tela_os, "enviar_arquivo_para_drive_usuario", lambda *_a, **_k: None
        ), patch.object(tela_os.webbrowser, "open", lambda *_a, **_k: True):
            resultado = tela_os.FrmOS.gerar_documento_pdf(
                fake, eh_os=True, forma_de_pagamento="manual", dados_os=sentinela
            )
        self.assertEqual(resultado, caminho)
        self.assertIs(capturado.get("dados_os"), sentinela)
        self.assertEqual(capturado.get("condicao_pagamento"), "manual")

        fonte = Path(tela_os.__file__).read_text(encoding="utf-8", errors="ignore")
        inicio = fonte.index("def aprovar_os")
        fim = fonte.index("def _show_alert_tooltip", inicio)
        trecho = fonte[inicio:fim]
        self.assertIn("_ultimos_dados_salvos = dados_salvos", trecho)
        self.assertIn("dados_os=dados_salvos", trecho)


if __name__ == "__main__":
    unittest.main()
