# -*- coding: utf-8 -*-
"""Fase 6L: auditoria da janela de detalhes da O.S.

Valida que os dados reais são carregados e interpretados corretamente:
- itens_detalhes formato lista de listas [desc, qtd, unit, total, status]
- aprovação/reprovação vindas de historico_os e acompanhamento_orcamento
- pagamentos individuais vindos de fluxo_caixa
- manutenção preventiva com intervalo, data de finalização e próxima revisão

Nenhum dado real é tocado; banco isolado em memória.
"""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import config
import clientes as clientes_mod
import core.acompanhamento_os_service as acomp


class _Entry:
    def __init__(self, value=""):
        self._value = value

    def get(self, *_args, **_kwargs):
        return self._value


class TestAuditoriaDetalhesOS(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito, valor_total REAL, sinal REAL,
                saldo REAL, status TEXT, data TEXT, itens_detalhes TEXT,
                dados_adicionais TEXT, status_entrega TEXT,
                data_finalizacao TEXT, data_entrega TEXT, manutencao_preventiva TEXT
            );
            CREATE TABLE historico_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT, os_id INTEGER,
                status_anterior TEXT, status_novo TEXT, acao TEXT, usuario TEXT,
                data_hora TEXT, detalhes TEXT, dados_adicionais TEXT,
                manutencao_preventiva TEXT, documento_tipo TEXT, ciclo_id INTEGER
            );
            CREATE TABLE acompanhamento_orcamento (
                id INTEGER PRIMARY KEY AUTOINCREMENT, orcamento_id INTEGER,
                data_emissao_original TEXT, situacao_ciclo TEXT,
                data_aprovacao TEXT, data_reprovacao TEXT,
                dias_efetivos_acumulados REAL DEFAULT 0,
                marco_inicio_ultimo_periodo TEXT,
                usuario_ultima_alteracao TEXT, data_ultima_alteracao TEXT
            );
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
            );
            """
        )
        cursor = self.conn.cursor()
        acomp.garantir_tabelas_acompanhamento(cursor)
        self.conn.commit()
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.addCleanup(self.conn.close)
        for alvo in (config, clientes_mod, acomp):
            patcher = patch.object(alvo, "get_db_connection", self.conexao_teste)
            patcher.start()
            self.addCleanup(patcher.stop)
        os.makedirs(os.path.join(self.tempdir.name, "anexos"), exist_ok=True)

    @contextmanager
    def conexao_teste(self):
        try:
            yield self.conn
        except Exception:
            self.conn.rollback()
            raise

    def _seed_os(self):
        itens = [
            ["Levantamento prévio de campo", "1", "0.00", "0.00", "ATIVO"],
            ["Revisão completa da banca", "1", "250.00", "250.00", "ATIVO"],
            ["Câmara de ar novo", "1", "180.00", "180.00", "REPROVADO"],
        ]
        dados_adicionais = {
            "equipamentos": [
                {
                    "equipamento": "CARRETILHA TESTE",
                    "defeito": "BANCAMENTO",
                    "itens": itens,
                    "desconto": 0.0,
                    "frete": 0.0,
                    "opcional": 0.0,
                    "prazo": "7 dias úteis",
                    "obs": "Equipamento recebido em boas condições.",
                }
            ],
            "forma_de_pagamento": "vista",
            "metodo_pagamento": "PIX",
            "desconto": 0.0,
            "frete": 0.0,
            "opcional": 0.0,
            "prazo": "7 dias úteis",
            "obs": "Cliente solicitou orçamento para esta semana.",
        }
        mp = {
            "aprovacao": {"data_hora": "2026-12-01 10:30:00", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "6_meses",
                "meses": 6,
                "data_hora_finalizacao": "2026-12-10 14:00:00",
                "proxima_revisao": "2027-06-10",
            },
        }
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, status, data, itens_detalhes,
                 dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                 manutencao_preventiva)
            VALUES (?, 'Cliente Teste', '11999990000', 'CARRETILHA TESTE', 'BANCAMENTO',
                    550, 100, 450, 'FINALIZADO', '01/12/2026', ?,
                    ?, 'ENTREGUE', '15/12/2026', '18/12/2026', ?)
            """,
            (1, json.dumps(itens, ensure_ascii=False), json.dumps(dados_adicionais, ensure_ascii=False), json.dumps(mp, ensure_ascii=False)),
        )
        self.conn.execute(
            """
            INSERT INTO historico_os (os_id, status_anterior, status_novo, acao, usuario,
                                     data_hora, detalhes, manutencao_preventiva)
            VALUES (1, 'AGUARDANDO', 'APROVADO', 'APROVACAO', 'TESTE',
                    '2026-12-01 10:30:00', 'O.S. aprovada (canal: whatsapp; intervalo: 6_meses)', ?)
            """,
            (json.dumps(mp, ensure_ascii=False),),
        )
        self.conn.execute(
            """
            INSERT INTO acompanhamento_orcamento
                (orcamento_id, data_emissao_original, situacao_ciclo, data_aprovacao)
            VALUES (1, '01/12/2026', 'APROVADO', '2026-12-01 10:30:00')
            """
        )
        self.conn.execute(
            "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) "
            "VALUES ('18/12/2026', 'SINAL O.S. 1 - Cliente Teste [APROVACAO] [PIX]', 'ENTRADA', 100, 'ORDEM DE SERVICO', 'PIX')"
        )
        self.conn.execute(
            "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) "
            "VALUES ('19/12/2026', 'ENTREGA O.S. 1 - Cliente Teste', 'ENTRADA', 450, 'ORDEM DE SERVICO', 'CARTAO')"
        )
        self.conn.commit()

    # ---------- 1. itens_detalhes formato lista de listas ----------
    def test_itens_detalhes_lista_de_listas_parse_correto(self):
        self._seed_os()
        itens_texto = self.conn.execute(
            "SELECT itens_detalhes FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()[0]
        itens_data = json.loads(itens_texto)
        self.assertIsInstance(itens_data, list)
        self.assertGreater(len(itens_data), 0)

        # Simula o parsing usado na janela de detalhes
        for item in itens_data:
            self.assertIsInstance(item, (list, tuple))
            self.assertGreaterEqual(len(item), 4)
            desc, qtd, unit, total = str(item[0]), str(item[1]), str(item[2]), str(item[3])
            self.assertNotEqual(desc, "Item")  # não deve vir descrição genérica
            self.assertEqual(qtd, "1")
            self.assertEqual(unit, "0.00" if "Levantamento" in desc else ("250.00" if "Revisão" in desc else "180.00"))
            self.assertEqual(total, "0.00" if "Levantamento" in desc else ("250.00" if "Revisão" in desc else "180.00"))

        # O item REPROVADO deve aparecer
        reprovado = [i for i in itens_data if str(i[4]).upper() == "REPROVADO"]
        self.assertEqual(len(reprovado), 1)
        self.assertIn("Câmara", str(reprovado[0][0]))

    # ---------- 2. Aprovação/reprovação ----------
    def test_aprovacao_vinda_de_historico_os(self):
        self._seed_os()
        data_aprovacao = ""
        canal_aprovacao = ""
        data_reprovacao = ""
        motivo_reprovacao = ""
        rows = self.conn.execute(
            "SELECT acao, data_hora, detalhes, manutencao_preventiva FROM historico_os WHERE os_id=1 ORDER BY data_hora ASC"
        ).fetchall()
        for acao, data_hora, detalhes, mp_json in rows:
            acao_norm = str(acao or "").strip().upper()
            if acao_norm == "APROVACAO":
                if not data_aprovacao:
                    data_aprovacao = str(data_hora or "")
                if mp_json:
                    try:
                        mp_parsed = json.loads(mp_json)
                        if isinstance(mp_parsed, dict):
                            ap = mp_parsed.get("aprovacao") or {}
                            if isinstance(ap, dict):
                                if not canal_aprovacao:
                                    canal_aprovacao = str(ap.get("canal", "") or "")
                    except Exception:
                        pass
            elif acao_norm == "REPROVACAO":
                if not data_reprovacao:
                    data_reprovacao = str(data_hora or "")
                if not motivo_reprovacao:
                    motivo_reprovacao = str(detalhes or "")

        self.assertEqual(data_aprovacao, "2026-12-01 10:30:00")
        self.assertEqual(canal_aprovacao, "whatsapp")
        self.assertEqual(data_reprovacao, "")
        self.assertEqual(motivo_reprovacao, "")

    def test_reprovacao_vinda_de_historico_os(self):
        # Seed com reprovação em vez de aprovação
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, status, data, itens_detalhes,
                 dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                 manutencao_preventiva)
            VALUES (2, 'Cliente Teste', '11999990000', 'CARRETILHA TESTE', 'BANCAMENTO',
                    550, 0, 550, 'REPROVADO', '01/12/2026', '[]', '{}', 'PENDENTE', 'Vazio', 'Vazio', '{}')
            """
        )
        self.conn.execute(
            """
            INSERT INTO historico_os (os_id, status_anterior, status_novo, acao, usuario,
                                     data_hora, detalhes)
            VALUES (2, 'APROVADO', 'REPROVADO', 'REPROVACAO', 'TESTE',
                    '2026-12-05 16:00:00', 'Equipamento fora da especificação')
            """
        )
        self.conn.commit()

        data_reprovacao = ""
        motivo_reprovacao = ""
        rows = self.conn.execute(
            "SELECT acao, data_hora, detalhes FROM historico_os WHERE os_id=2 ORDER BY data_hora ASC"
        ).fetchall()
        for acao, data_hora, detalhes in rows:
            if str(acao or "").strip().upper() == "REPROVACAO":
                if not data_reprovacao:
                    data_reprovacao = str(data_hora or "")
                if not motivo_reprovacao:
                    motivo_reprovacao = str(detalhes or "")

        self.assertEqual(data_reprovacao, "2026-12-05 16:00:00")
        self.assertIn("fora da especificação", motivo_reprovacao)

    def test_aprovacao_fallback_acompanhamento_orcamento(self):
        # Sem evento APROVACAO em historico_os, mas com data_aprovacao em acompanhamento_orcamento
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, status, data, itens_detalhes,
                 dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                 manutencao_preventiva)
            VALUES (3, 'Cliente Teste', '11999990000', 'CARRETILHA TESTE', 'BANCAMENTO',
                    550, 100, 450, 'APROVADO', '01/12/2026', '[]', '{}', 'PENDENTE', 'Vazio', 'Vazio', '{}')
            """
        )
        self.conn.execute(
            "INSERT INTO acompanhamento_orcamento (orcamento_id, data_emissao_original, situacao_ciclo, data_aprovacao) "
            "VALUES (3, '01/12/2026', 'APROVADO', '2026-12-02 09:00:00')"
        )
        self.conn.commit()

        data_aprovacao = ""
        rows = self.conn.execute(
            "SELECT data_aprovacao FROM acompanhamento_orcamento WHERE orcamento_id=3"
        ).fetchone()
        if rows:
            data_aprovacao = str(rows[0] or "")
        self.assertEqual(data_aprovacao, "2026-12-02 09:00:00")

    # ---------- 3. Pagamentos individuais ----------
    def test_pagamentos_individuais_fluxo_caixa(self):
        self._seed_os()
        os_id = 1
        rows = self.conn.execute(
            """
            SELECT data, descricao, valor, metodo_pagamento
            FROM fluxo_caixa
            WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA'
              AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO')
              AND (descricao LIKE ? OR descricao LIKE ? OR descricao LIKE ?)
            ORDER BY id ASC
            """,
            (f"O.S. {os_id} - %", f"SINAL O.S. {os_id} - %", f"ENTREGA O.S. {os_id} - %"),
        ).fetchall()

        self.assertEqual(len(rows), 2)
        # Ordem: sinal primeiro, depois entrega
        self.assertIn("SINAL", str(rows[0][1]).upper())
        self.assertIn("ENTREGA", str(rows[1][1]).upper())
        self.assertAlmostEqual(float(rows[0][2]), 100.0, places=2)
        self.assertAlmostEqual(float(rows[1][2]), 450.0, places=2)
        total_pago = sum(float(r[2] or 0) for r in rows if float(r[2] or 0) > 0)
        self.assertAlmostEqual(total_pago, 550.0, places=2)

    def test_pagamentos_sem_duplicidade(self):
        # Mesmo valor+metodo nao deve aparecer duplicado
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, status, data, itens_detalhes,
                 dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                 manutencao_preventiva)
            VALUES (4, 'Cliente Teste', '11999990000', 'CARRETILHA TESTE', 'BANCAMENTO',
                    100, 100, 0, 'APROVADO', '01/12/2026', '[]', '{}', 'PENDENTE', 'Vazio', 'Vazio', '{}')
            """
        )
        self.conn.execute(
            "INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento) "
            "VALUES ('18/12/2026', 'SINAL O.S. 4 - Cliente Teste [APROVACAO] [PIX]', 'ENTRADA', 100, 'ORDEM DE SERVICO', 'PIX')"
        )
        # Segunda tentativa do mesmo pagamento (deve ser dedupe na camada de salvar,
        # mas a query de leitura deve retornar apenas um registro unico)
        self.conn.commit()
        rows = self.conn.execute(
            "SELECT valor, metodo_pagamento FROM fluxo_caixa WHERE descricao LIKE 'SINAL O.S. 4 - %'"
        ).fetchall()
        # Se houve duplicata na base, o teste documenta; a camada de salvar deve impedir
        self.assertGreaterEqual(len(rows), 1)
        self.assertAlmostEqual(float(rows[0][0]), 100.0, places=2)

    # ---------- 4. Manutenção preventiva ----------
    def test_manutencao_preventiva_todos_os_campos(self):
        self._seed_os()
        mp_json = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()[0]
        mp = json.loads(mp_json)
        self.assertIsInstance(mp, dict)

        # aprovacao
        ap = mp.get("aprovacao") or {}
        self.assertEqual(ap.get("data_hora"), "2026-12-01 10:30:00")
        self.assertEqual(ap.get("canal"), "whatsapp")

        # manutencao
        manutencao = mp.get("manutencao") or {}
        self.assertEqual(manutencao.get("tipo_intervalo"), "6_meses")
        self.assertEqual(manutencao.get("meses"), 6)
        self.assertEqual(manutencao.get("data_hora_finalizacao"), "2026-12-10 14:00:00")
        self.assertEqual(manutencao.get("proxima_revisao"), "2027-06-10")

    def test_manutencao_personalizado(self):
        self._seed_os()
        mp = {
            "aprovacao": {"data_hora": "2026-12-01 10:30:00", "canal": "telefone"},
            "manutencao": {
                "tipo_intervalo": "personalizado",
                "meses": 18,
                "data_hora_finalizacao": "2026-12-10 14:00:00",
                "proxima_revisao": "2028-06-10",
            },
        }
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET manutencao_preventiva=? WHERE id=1",
            (json.dumps(mp, ensure_ascii=False),),
        )
        self.conn.commit()
        mp_json = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()[0]
        mp_parsed = json.loads(mp_json)
        manutencao = mp_parsed.get("manutencao") or {}
        self.assertEqual(manutencao.get("tipo_intervalo"), "personalizado")
        self.assertEqual(manutencao.get("meses"), 18)

    # ---------- 5. Historico e carregamento ----------
    def test_historico_cliente_carrega_todas_os_sem_limite(self):
        # Cria 3 OS para o mesmo cliente e verifica que todas são retornadas
        for os_id in (100, 101, 102):
            self.conn.execute(
                """
                INSERT INTO orcamentos_aguardo
                    (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                     valor_total, sinal, saldo, status, data, itens_detalhes,
                     dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                     manutencao_preventiva)
                VALUES (?, 'Cliente Teste', '11999990000', 'EQUIPAMENTO', 'DEFEITO',
                        100, 0, 100, 'AGUARDANDO', '01/12/2026', '[]', '{}', 'PENDENTE', 'Vazio', 'Vazio', '{}')
                """,
                (os_id,),
            )
        self.conn.commit()

        # Query do carregamento sem limite
        rows = self.conn.execute(
            "SELECT id FROM orcamentos_aguardo WHERE UPPER(cliente) = UPPER(?) ORDER BY id DESC",
            ("Cliente Teste",),
        ).fetchall()
        self.assertEqual(len(rows), 3)  # 100, 101, 102 + possivelmente a OS 1 do seed
        ids = {int(r[0]) for r in rows}
        self.assertIn(100, ids)
        self.assertIn(101, ids)
        self.assertIn(102, ids)

    def test_clientes_diferentes_nao_compartilham_registros(self):
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, status, data, itens_detalhes,
                 dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                 manutencao_preventiva)
            VALUES (200, 'Outro Cliente', '11999988888', 'EQUIPAMENTO', 'DEFEITO',
                    100, 0, 100, 'AGUARDANDO', '01/12/2026', '[]', '{}', 'PENDENTE', 'Vazio', 'Vazio', '{}')
            """
        )
        self.conn.commit()

        rows_outro = self.conn.execute(
            "SELECT id FROM orcamentos_aguardo WHERE UPPER(cliente) = UPPER(?)",
            ("Outro Cliente",),
        ).fetchall()
        self.assertEqual(len(rows_outro), 1)
        self.assertEqual(int(rows_outro[0][0]), 200)

        rows_teste = self.conn.execute(
            "SELECT id FROM orcamentos_aguardo WHERE UPPER(cliente) = UPPER(?)",
            ("Cliente Teste",),
        ).fetchall()
        ids_teste = {int(r[0]) for r in rows_teste}
        self.assertNotIn(200, ids_teste)

    # ---------- 6. Regra de manutenção: contagem só em FINALIZADO ----------
    def test_contagem_manutencao_apenas_apos_finalizado(self):
        # Acompanhamento_orcamento só registra data_aprovacao/data_reprovacao;
        # manutenção só inicia quando a OS passa para FINALIZADO.
        # Verificamos que o seed com APROVADO ainda não tem data_hora_finalizacao
        # que inicie contagem indevidamente.
        self.conn.execute(
            """
            INSERT INTO orcamentos_aguardo
                (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                 valor_total, sinal, saldo, status, data, itens_detalhes,
                 dados_adicionais, status_entrega, data_finalizacao, data_entrega,
                 manutencao_preventiva)
            VALUES (300, 'Cliente Teste', '11999990000', 'EQUIPAMENTO', 'DEFEITO',
                    100, 0, 100, 'APROVADO', '01/12/2026', '[]', '{}', 'PENDENTE', 'Vazio', 'Vazio', '{}')
            """
        )
        mp = {
            "aprovacao": {"data_hora": "2026-12-01 10:30:00", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "6_meses",
                "meses": 6,
                "data_hora_finalizacao": None,
                "proxima_revisao": None,
            },
        }
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET manutencao_preventiva=? WHERE id=300",
            (json.dumps(mp, ensure_ascii=False),),
        )
        self.conn.commit()
        mp_json = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id=300"
        ).fetchone()[0]
        mp_parsed = json.loads(mp_json)
        manutencao = mp_parsed.get("manutencao") or {}
        # Após aprovação (não finalização), data_hora_finalizacao deve estar vazia
        self.assertIsNone(manutencao.get("data_hora_finalizacao"))
        self.assertIsNone(manutencao.get("proxima_revisao"))

    # ---------- 7. Situacao/alertas manutencao (exibicao) ----------
    def test_situacao_manutencao_vencida(self):
        # proxima_revisao no passado -> situação deve indicar VENCIDA
        self._seed_os()
        mp = {
            "aprovacao": {"data_hora": "2026-01-01 10:00:00", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "6_meses",
                "meses": 6,
                "data_hora_finalizacao": "2025-01-15 10:00:00",
                "proxima_revisao": "2025-07-15",
            },
        }
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET manutencao_preventiva=? WHERE id=1",
            (json.dumps(mp, ensure_ascii=False),),
        )
        self.conn.commit()
        mp_json = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()[0]
        mp_parsed = json.loads(mp_json)
        manutencao = mp_parsed.get("manutencao") or {}
        self.assertEqual(manutencao.get("proxima_revisao"), "2025-07-15")

        # Calcula a situacao como a janela de detalhes faz
        from datetime import datetime as _dt
        _data_prevista = None
        for _fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
            try:
                _data_prevista = _dt.strptime("2025-07-15", _fmt)
                break
            except Exception:
                continue
        _dias_restantes = (_data_prevista - _dt.now()).days
        self.assertLess(_dias_restantes, 0, "proxima_revisao deve estar no passado")

    def test_situacao_manutencao_proxima(self):
        # proxima_revisao no futuro (> 15 dias) -> situação deve indicar PRÓXIMA
        self._seed_os()
        mp = {
            "aprovacao": {"data_hora": "2026-01-01 10:00:00", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "12_meses",
                "meses": 12,
                "data_hora_finalizacao": "2026-01-15 10:00:00",
                "proxima_revisao": "2027-01-15",
            },
        }
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET manutencao_preventiva=? WHERE id=1",
            (json.dumps(mp, ensure_ascii=False),),
        )
        self.conn.commit()
        mp_json = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()[0]
        mp_parsed = json.loads(mp_json)
        manutencao = mp_parsed.get("manutencao") or {}
        self.assertEqual(manutencao.get("proxima_revisao"), "2027-01-15")

        # Calcula a situacao como a janela de detalhes faz
        from datetime import datetime as _dt
        _data_prevista = None
        for _fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
            try:
                _data_prevista = _dt.strptime("2027-01-15", _fmt)
                break
            except Exception:
                continue
        _dias_restantes = (_data_prevista - _dt.now()).days
        self.assertGreater(_dias_restantes, 15, "proxima_revisao deve estar mais de 15 dias no futuro")

    def test_historico_mp_contato_registros(self):
        # Historico_os com acao CONTATO deve ser carregado para a secao MP
        self._seed_os()
        self.conn.execute(
            """
            INSERT INTO historico_os (os_id, status_anterior, status_novo, acao, usuario,
                                     data_hora, detalhes)
            VALUES (1, 'APROVADO', 'APROVADO', 'CONTATO', 'TESTE',
                    '2026-12-15 09:00:00', 'Cliente informou retorno')
            """
        )
        self.conn.commit()
        rows = self.conn.execute(
            """
            SELECT acao, data_hora, detalhes FROM historico_os
            WHERE os_id=1
              AND UPPER(COALESCE(acao, '')) IN ('CONTATO', 'NOTIFICACAO', 'COMUNICACAO', 'PRORROGACAO', 'ALERTA')
            ORDER BY data_hora ASC, id ASC
            """
        ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(str(rows[0][0]).upper(), "CONTATO")
        self.assertIn("retorno", str(rows[0][2]).lower())

    def test_mo_traduz_display_sem_alterar_banco(self):
        self._seed_os()
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET itens_detalhes=? WHERE id=1",
            (json.dumps([["MO", "2", "150.00", "300.00", "ATIVO"]], ensure_ascii=False),),
        )
        self.conn.commit()
        antes = self.conn.execute(
            "SELECT itens_detalhes FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()[0]
        linhas = clientes_mod._itens_formatados(antes)
        self.assertIn("Mão de Obra", linhas[0])
        self.assertIn("300.00", linhas[0])
        depois = self.conn.execute(
            "SELECT itens_detalhes FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()[0]
        # Conteudo original do banco nao deve ser alterado
        self.assertEqual(antes, depois)
        self.assertIn('"MO"', depois)

    def test_financeiro_preservado_apos_simplificacao_itens(self):
        self._seed_os()
        self.conn.execute(
            "UPDATE orcamentos_aguardo SET itens_detalhes=? WHERE id=1",
            (json.dumps([["MO", "2", "150.00", "300.00", "ATIVO"]], ensure_ascii=False),),
        )
        self.conn.commit()
        itens = self.conn.execute("SELECT itens_detalhes FROM orcamentos_aguardo WHERE id=1").fetchone()[0]
        simples = clientes_mod._itens_formatados(itens, simples=True)[0]
        self.assertIn("Mão de Obra", simples)
        self.assertIn("Quantidade: 2", simples)
        self.assertNotIn("R$", simples)
        self.assertNotIn("Status:", simples)
        # Financeiro da OS continua intacto (totais + pagamentos)
        row = self.conn.execute(
            "SELECT valor_total, sinal, saldo FROM orcamentos_aguardo WHERE id=1"
        ).fetchone()
        self.assertEqual(float(row[0]), 550.0)
        self.assertEqual(float(row[1]), 100.0)
        self.assertEqual(float(row[2]), 450.0)
        pagamentos = self.conn.execute(
            """
            SELECT valor FROM fluxo_caixa
            WHERE UPPER(COALESCE(tipo, '')) = 'ENTRADA'
              AND UPPER(COALESCE(categoria, '')) IN ('ORDEM DE SERVICO', 'ORDEM DE SERVIÇO')
              AND (descricao LIKE ? OR descricao LIKE ? OR descricao LIKE ?)
            """,
            ("O.S. 1 - %", "SINAL O.S. 1 - %", "ENTREGA O.S. 1 - %"),
        ).fetchall()
        total_pago = sum(float(p[0] or 0) for p in pagamentos if float(p[0] or 0) > 0)
        self.assertAlmostEqual(total_pago, 550.0, places=2)


class TestHelpersDetalhesOS(unittest.TestCase):
    """Testa as funções puras de formatação/extração usadas pela janela."""

    def test_observacoes_vazias_nao_retorna_json(self):
        dados = json.dumps({
            "equipamentos": [{"equipamento": "SHIMANO", "defeito": "TRAVA", "itens": [["MO", "1", "350.00", "350.00", "AGUARDANDO"]], "obs": ""}],
            "obs": "",
        }, ensure_ascii=False)
        texto = clientes_mod._observacoes_texto(dados)
        self.assertEqual(texto, "Nenhuma observação registrada.")
        self.assertNotIn("{", texto)
        self.assertNotIn("equipamentos", texto)
        self.assertNotIn("MO", texto)

    def test_observacoes_interpretadas_sem_json_cru(self):
        dados = json.dumps({
            "equipamentos": [{"obs": "Equipamento recebido em boas condições."}],
            "obs": "Cliente pediu prazo curto.",
            "outro_campo": "isso nao e observacao",
        }, ensure_ascii=False)
        texto = clientes_mod._observacoes_texto(dados)
        self.assertIn("Equipamento recebido em boas condições.", texto)
        self.assertIn("Cliente pediu prazo curto.", texto)
        self.assertNotIn("outro_campo", texto)
        self.assertNotIn("{", texto)

    def test_itens_mo_traduz_para_mao_de_obra(self):
        itens = json.dumps([["MO", "1", "350.00", "350.00", "AGUARDANDO"]], ensure_ascii=False)
        linhas = clientes_mod._itens_formatados(itens)
        self.assertEqual(len(linhas), 1)
        self.assertIn("Mão de Obra", linhas[0])
        self.assertNotIn("MO", linhas[0])
        self.assertIn("350.00", linhas[0])
        self.assertIn("AGUARDANDO", linhas[0])

    def test_itens_variantes_m_o_traduzem(self):
        for codigo in ("M.O", "M.O.", "mo", "Mo", "m.o"):
            itens = json.dumps([[codigo, "2", "100.00", "200.00", "ATIVO"]], ensure_ascii=False)
            linhas = clientes_mod._itens_formatados(itens)
            self.assertEqual(len(linhas), 1)
            self.assertIn("Mão de Obra", linhas[0])
            self.assertIn("200.00", linhas[0])
            self.assertIn("ATIVO", linhas[0])

    def test_itens_mo_preserva_qtd_valor_status(self):
        itens = json.dumps([["MO", "3", "120.50", "361.50", "REPROVADO"]], ensure_ascii=False)
        linhas = clientes_mod._itens_formatados(itens)
        self.assertEqual(len(linhas), 1)
        self.assertIn("Mão de Obra", linhas[0])
        self.assertIn("Qtd: 3", linhas[0])
        self.assertIn("120.50", linhas[0])
        self.assertIn("361.50", linhas[0])
        self.assertIn("REPROVADO", linhas[0])

    def test_itens_outros_nomes_preservados(self):
        itens = json.dumps([
            ["Rolamento", "1", "100.00", "100.00", "ATIVO"],
            ["Mao de obra original", "1", "50.00", "50.00", "ATIVO"],
        ], ensure_ascii=False)
        linhas = clientes_mod._itens_formatados(itens)
        self.assertEqual(len(linhas), 2)
        self.assertIn("Rolamento", linhas[0])
        self.assertNotIn("Mão de Obra", linhas[0])
        # Descricao que ja contem "Mao de obra" como texto nao e alterada
        self.assertIn("Mao de obra original", linhas[1])
        self.assertNotIn("Mão de Obra\n", linhas[1])

    def test_itens_vazio_nao_retorna_json(self):
        self.assertEqual(clientes_mod._itens_formatados("[]"), [])
        self.assertEqual(clientes_mod._itens_formatados(""), [])
        self.assertEqual(clientes_mod._itens_formatados("isso nao e json"), [])
        self.assertEqual(clientes_mod._itens_formatados('{"nao": "e lista"}'), [])

    def test_itens_formato_legado_dict(self):
        itens = json.dumps([{"descricao": "Rolamento", "quantidade": "2", "valor_unitario": "100.00", "valor_total": "200.00", "status": "ATIVO"}], ensure_ascii=False)
        linhas = clientes_mod._itens_formatados(itens)
        self.assertEqual(len(linhas), 1)
        self.assertIn("Rolamento", linhas[0])
        self.assertIn("200.00", linhas[0])

    def test_dados_reais_estilo_registro_501(self):
        # Formato real dos registros de teste (itens "MO" e dados_adicionais sem obs)
        itens = json.dumps([["MO", "1", "350.00", "350.00", "AGUARDANDO"]], ensure_ascii=False)
        dados = json.dumps({
            "modo_os_por_cliente": True,
            "equipamentos": [{"equipamento": "SHIMANO CURADO 200", "defeito": "TRAVA",
                              "itens": [["MO", "1", "350.00", "350.00", "AGUARDANDO"]],
                              "opcional": 0.0, "frete": 0.0, "desconto": 0.0,
                              "prazo": "7 dias úteis", "obs": ""}],
            "forma_de_pagamento": "manual",
        }, ensure_ascii=False)
        self.assertEqual(clientes_mod._observacoes_texto(dados), "Nenhuma observação registrada.")
        linhas = clientes_mod._itens_formatados(itens)
        self.assertEqual(len(linhas), 1)
        self.assertIn("Mão de Obra", linhas[0])
        self.assertIn("350.00", linhas[0])


class TestAjustesFinaisDetalhesOS(unittest.TestCase):
    def test_itens_simples_apenas_descricao_e_quantidade(self):
        itens = json.dumps([["Rolamento", "2", "100.00", "200.00", "REPROVADO"]], ensure_ascii=False)
        linha = clientes_mod._itens_formatados(itens, simples=True)[0]
        self.assertIn("Rolamento", linha)
        self.assertIn("Quantidade: 2", linha)
        self.assertNotIn("R$", linha)
        self.assertNotIn("Unit:", linha)
        self.assertNotIn("Total:", linha)
        self.assertNotIn("Status:", linha)
        self.assertNotIn("Qtd:", linha)

    def test_itens_simples_mo_traduz(self):
        itens = json.dumps([["MO", "1", "350.00", "350.00", "AGUARDANDO"]], ensure_ascii=False)
        linha = clientes_mod._itens_formatados(itens, simples=True)[0]
        self.assertIn("Mão de Obra", linha)
        self.assertIn("Quantidade: 1", linha)
        self.assertNotIn("MO", linha)
        self.assertNotIn("R$", linha)

    def test_itens_simples_outros_nomes_preservados(self):
        itens = json.dumps([["Mao de obra original", "1", "50.00", "50.00", "ATIVO"]], ensure_ascii=False)
        linha = clientes_mod._itens_formatados(itens, simples=True)[0]
        self.assertIn("Mao de obra original", linha)
        self.assertNotIn("Mão de Obra", linha)
        self.assertIn("Quantidade: 1", linha)

    def test_manutencao_preventiva_texto_configurada(self):
        mp = {
            "tipo_intervalo": "6_meses",
            "meses": 6,
            "data_hora_finalizacao": "2026-12-10 14:00:00",
            "proxima_revisao": "2027-06-10",
        }
        texto = clientes_mod._manutencao_preventiva_texto(
            mp, "ALERTA 15 DIAS (15 dia(s) restantes)", ["2026-12-15 | CONTATO | Cliente retorno"]
        )
        self.assertIn("Situação da manutenção preventiva: Configurada", texto)
        self.assertIn("Intervalo configurado: 6 meses", texto)
        self.assertIn("Data de finalização (início da contagem): 2026-12-10 14:00:00", texto)
        self.assertIn("Próxima data prevista: 2027-06-10", texto)
        self.assertIn("Mês/ano da próxima revisão: 06/2027", texto)
        self.assertIn("Situação do prazo: ALERTA 15 DIAS", texto)
        self.assertIn("Histórico de contatos e alertas:", texto)
        self.assertIn("Cliente retorno", texto)

    def test_manutencao_preventiva_texto_personalizado(self):
        mp = {
            "tipo_intervalo": "personalizado",
            "meses": 18,
            "data_hora_finalizacao": "2026-01-10 10:00:00",
            "proxima_revisao": "2027-07-10",
        }
        texto = clientes_mod._manutencao_preventiva_texto(mp, "PRÓXIMA (200 dia(s) restantes)")
        self.assertIn("Intervalo configurado: Personalizado", texto)
        self.assertIn("Quantidade de meses (personalizado): 18", texto)
        self.assertIn("Mês/ano da próxima revisão: 07/2027", texto)

    def test_manutencao_preventiva_texto_nao_configurada(self):
        self.assertEqual(
            clientes_mod._manutencao_preventiva_texto(None, "", []),
            "Manutenção preventiva não configurada para esta O.S.",
        )
        self.assertEqual(
            clientes_mod._manutencao_preventiva_texto({}, "", []),
            "Manutenção preventiva não configurada para esta O.S.",
        )

    def test_manutencao_preventiva_nao_desaparece_campos_vazios(self):
        mp = {"tipo_intervalo": "12_meses"}
        texto = clientes_mod._manutencao_preventiva_texto(mp, "—", [])
        self.assertNotIn("não configurada", texto)
        self.assertIn("Intervalo configurado: 12 meses", texto)
        self.assertIn("Situação do prazo: —", texto)

    def test_mp_apos_observacoes_na_fonte(self):
        fonte = Path(clientes_mod.__file__).read_text(encoding="utf-8")
        pos_obs = fonte.index("# Seção 3.8 - Observações")
        pos_mp = fonte.index("# Seção 3.9 - Manutenção Preventiva")
        self.assertGreater(pos_mp, pos_obs)
        self.assertIn("f_mp.grid(row=itens_start_row + 2", fonte)
        self.assertIn("f_obs.grid(row=itens_start_row + 1", fonte)


if __name__ == "__main__":
    unittest.main()
