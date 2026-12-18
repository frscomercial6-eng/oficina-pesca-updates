# -*- coding: utf-8 -*-
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import os_repository, os_service
from core.financeiro.repository import obter_total_recebido_os
from core.os_service import validar_sinal_manual
import tela_os


class FluxoFinanceiroOS(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY, cliente TEXT, telefone_cliente_whatsapp TEXT,
                equipamento TEXT, defeito TEXT, resumo_equipamento_defeito TEXT,
                valor_total REAL, sinal REAL, saldo REAL, status TEXT, data TEXT,
                itens_detalhes TEXT, dados_adicionais TEXT, status_entrega TEXT DEFAULT 'PENDENTE'
            );
            CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
            );
            CREATE TABLE os_filhos (
                id INTEGER PRIMARY KEY, os_id INTEGER NOT NULL REFERENCES orcamentos_aguardo(id)
            );
            CREATE TABLE exclusoes_os (os_id INTEGER);
            CREATE TRIGGER registra_exclusao_os AFTER DELETE ON orcamentos_aguardo
            BEGIN INSERT INTO exclusoes_os VALUES (OLD.id); END;
            INSERT INTO orcamentos_aguardo
                (id, cliente, valor_total, sinal, saldo, status, itens_detalhes, dados_adicionais)
                VALUES (501, 'Cliente', 360, 180, 180, 'APROVADO', '[]', '{}');
            INSERT INTO os_filhos VALUES (1, 501);
            INSERT INTO fluxo_caixa (data, descricao, tipo, valor, categoria, metodo_pagamento)
                VALUES ('15/11/2026', 'SINAL O.S. 501 - Cliente [APROVACAO] [PIX]',
                        'ENTRADA', 180, 'ORDEM DE SERVICO', 'PIX');
            """
        )

    def tearDown(self):
        self.conn.close()

    def test_cenario_original_360_com_sinal_180_e_saldo_180(self):
        self.assertEqual(
            self.conn.execute("SELECT valor_total, sinal, saldo FROM orcamentos_aguardo WHERE id=501").fetchone(),
            (360.0, 180.0, 180.0),
        )
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 18000)

    def conexao_teste(self):
        return self.conn

    def salvar(self, total, itens="[]", pagamentos=None):
        dados = {
            "cliente": "Cliente", "total": total, "status": "APROVADO",
            "data": "15/11/2026", "itens_json": itens, "dados_adicionais": "{}",
        }
        with patch.object(os_repository, "get_db_connection", self.conexao_teste):
            os_repository.salvar_orcamento_aguardo_oficial(
                501, dados, sinal=180, saldo=total - 180, pagamentos=pagamentos,
                valor_recebido=sum(valor for _, valor in pagamentos or []),
                recalcular_saldo=pagamentos is None,
                operation_id=str(uuid.uuid4()) if pagamentos else None,
            )

    def test_reabertura_preserva_recebimento_id_e_registros_relacionados(self):
        self.salvar(395, '[["Peça", "1", "35", "35", "ATIVO"]]')
        row = self.conn.execute(
            "SELECT id, valor_total, sinal, saldo, status_entrega FROM orcamentos_aguardo WHERE id=501"
        ).fetchone()
        self.assertEqual(row, (501, 395.0, 180.0, 215.0, "PENDENTE"))
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 18000)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT os_id FROM os_filhos").fetchone()[0], 501)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM exclusoes_os").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_salvar_novamente_sem_pagamentos_nao_duplica_sinal(self):
        self.salvar(395)
        self.salvar(395)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 1)
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 18000)

    def test_financeiro_e_dashboard_refletem_lancamentos_e_saldo_sem_soma_duplicada(self):
        from core.financeiro import repository as financeiro_repository
        import menu

        self.salvar(395)
        with patch.object(financeiro_repository, "get_db_connection", self.conexao_teste):
            registros, saldo_financeiro, por_meio = financeiro_repository.listar_lancamentos_financeiro(
                "15/11/2026", "15/11/2026"
            )
        self.assertEqual(len(registros), 1)
        self.assertEqual(registros[0][4], 180)
        self.assertEqual(saldo_financeiro, 180)
        self.assertEqual(por_meio, [("PIX", 180)])

        with patch.object(menu, "get_db_connection", self.conexao_teste), patch.object(
            menu, "listar_os_rejeitados_abandono_dashboard",
            return_value={"itens_card": [], "tem_aviso1": False, "tem_aviso2": False},
        ):
            indicadores = menu.FrmMenu._obter_indicadores_oficina(__import__("types").SimpleNamespace())
        self.assertEqual(indicadores["receber"], 215)

    def test_recebimento_adicional_explicitamente_informado(self):
        self.salvar(395, pagamentos=[("DINHEIRO", 20)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 2)
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 20000)

    def test_entrega_adicional_legitima_e_idempotencia_sem_novos_pagamentos(self):
        from core.financeiro.repository import registrar_recebimentos_os

        cursor = self.conn.cursor()
        operation_id = str(uuid.uuid4())
        self.conn.execute("BEGIN IMMEDIATE")
        registrar_recebimentos_os(
            cursor, 501, "Cliente", [("PIX", 50)], 50, "ENTREGA", "15/11/2026",
            operation_id=operation_id,
        )
        self.conn.commit()
        self.conn.execute("BEGIN IMMEDIATE")
        self.assertTrue(registrar_recebimentos_os(cursor, 501, "Cliente", [], 0, "ENTREGA", "15/11/2026") is False)
        self.conn.commit()
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 23000)

    def equipamentos_total_395(self):
        return [{
            "equipamento": "Carretilha", "defeito": "Revisao",
            "itens": [
                ["Servico original", "1", "360", 360, "ATIVO"],
                ["Peca", "1", "35", 35, "ATIVO"],
            ],
            "desconto": 0, "frete": 0, "opcional": 0,
        }]

    def salvar_via_servico(self, **kwargs):
        with (
            patch.object(os_service, "get_db_connection", self.conexao_teste),
            patch.object(os_repository, "get_db_connection", self.conexao_teste),
            patch.object(os_service, "enviar_registro_os_central_silencioso"),
        ):
            return os_service.salvar_os_completa(
                501, "Cliente", "", "", self.equipamentos_total_395(),
                status="APROVADO", **kwargs,
            )

    def salvar_via_tela(self, **kwargs):
        with (
            patch.object(tela_os, "salvar_os_completa_service", os_service.salvar_os_completa),
            patch.object(os_service, "get_db_connection", self.conexao_teste),
            patch.object(os_repository, "get_db_connection", self.conexao_teste),
            patch.object(os_service, "enviar_registro_os_central_silencioso"),
        ):
            return tela_os.salvar_os_completa(
                501, "Cliente", "", "", self.equipamentos_total_395(),
                status="APROVADO", **kwargs,
            )

    def test_wrapper_tela_salva_com_sinal_manual_e_sem_sinal(self):
        resultado = self.salvar_via_tela(
            forma_pagamento="manual", sinal_efetivo=35,
            pagamentos=[("PIX", 35)], operation_id=str(uuid.uuid4()),
        )
        self.assertTrue(resultado)
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 21500)

        self.salvar_via_tela(
            forma_pagamento=None, sinal_efetivo=None, pagamentos=None,
            recalcular_saldo=True,
        )
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 21500)
        self.assertEqual(
            self.conn.execute("SELECT valor_total, sinal, saldo FROM orcamentos_aguardo WHERE id=501").fetchone(),
            (395.0, 215.0, 180.0),
        )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 2)

    def test_reprocessamento_da_mesma_confirmacao_pela_tela_nao_duplica(self):
        operation_id = str(uuid.uuid4())
        kwargs = {
            "forma_pagamento": "manual", "sinal_efetivo": 35,
            "pagamentos": [("PIX", 35)], "operation_id": operation_id,
        }
        self.assertTrue(self.salvar_via_tela(**kwargs))
        self.assertTrue(self.salvar_via_tela(**kwargs))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 2)
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 21500)

    def test_sinal_manual_positivo_ate_saldo_devido(self):
        with patch.object(os_service, "get_db_connection", self.conexao_teste):
            self.assertEqual(validar_sinal_manual(501, "215,00", 395), 215.0)
            with self.assertRaises(ValueError):
                validar_sinal_manual(501, "215,01", 395)
            with self.assertRaises(ValueError):
                validar_sinal_manual(501, "0", 395)

    def test_sinal_manual_confirmado_registra_parcela_e_atualiza_saldo(self):
        self.salvar_via_servico(
            forma_pagamento="manual", sinal_efetivo=75,
            pagamentos=[("PIX", 75)], operation_id=str(uuid.uuid4()),
        )
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 25500)
        self.assertEqual(
            self.conn.execute("SELECT sinal, saldo FROM orcamentos_aguardo WHERE id=501").fetchone(),
            (255.0, 140.0),
        )

    def test_sinal_manual_acima_do_saldo_nao_registra_pagamento(self):
        with self.assertRaises(ValueError):
            self.salvar_via_servico(
                forma_pagamento="manual", sinal_efetivo=216,
                pagamentos=[("PIX", 216)], operation_id=str(uuid.uuid4()),
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 1)

    def test_pagamento_na_entrega_nao_registra_parcelas_na_aprovacao(self):
        self.salvar_via_servico(
            forma_pagamento="100%_entrega", sinal_efetivo=215,
            pagamentos=[("PIX", 215)], operation_id=str(uuid.uuid4()),
        )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 1)

    def test_repetir_uuid_da_aprovacao_nao_duplica_lancamentos(self):
        from core.financeiro.repository import registrar_recebimentos_os

        operation_id = str(uuid.uuid4())
        def registrar():
            cursor = self.conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            result = registrar_recebimentos_os(
                cursor, 501, "Cliente", [("PIX", 180)], 180,
                "APROVACAO", "15/11/2026", operation_id=operation_id,
            )
            self.conn.commit()
            return result

        self.assertTrue(registrar())
        self.assertFalse(registrar())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 1)

    def test_pagamentos_iguais_com_uuids_novos_sao_registrados(self):
        from core.financeiro.repository import registrar_recebimentos_os

        for _ in range(2):
            cursor = self.conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            self.assertTrue(registrar_recebimentos_os(
                cursor, 501, "Cliente", [("DINHEIRO", 25)], 25,
                "APROVACAO", "15/11/2026", operation_id=str(uuid.uuid4()),
            ))
            self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 3)

    def test_uuid_reutilizado_com_os_etapa_ou_valores_divergentes_e_rejeitado(self):
        from core.financeiro.repository import registrar_recebimentos_os

        operation_id = str(uuid.uuid4())
        cursor = self.conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        registrar_recebimentos_os(
            cursor, 501, "Cliente", [("PIX", 25)], 25,
            "APROVACAO", "15/11/2026", operation_id=operation_id,
        )
        self.conn.commit()
        for os_id, etapa, pagamentos in (
            (502, "APROVACAO", [("PIX", 25)]),
            (501, "ENTREGA", [("PIX", 25)]),
            (501, "APROVACAO", [("PIX", 26)]),
        ):
            with self.subTest(os_id=os_id, etapa=etapa, pagamentos=pagamentos):
                cursor = self.conn.cursor()
                cursor.execute("BEGIN IMMEDIATE")
                with self.assertRaisesRegex(ValueError, "UUID reutilizado"):
                    registrar_recebimentos_os(
                        cursor, os_id, "Cliente", pagamentos, sum(v for _, v in pagamentos),
                        etapa, "15/11/2026", operation_id=operation_id,
                    )
                self.conn.rollback()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 2)

    def test_falha_em_parcela_reverte_operacao_e_lancamentos_parciais(self):
        from core.financeiro.repository import registrar_recebimentos_os

        self.conn.execute("""
            CREATE TRIGGER falhar_parcela_teste BEFORE INSERT ON fluxo_caixa
            WHEN NEW.valor = 75
            BEGIN SELECT RAISE(ABORT, 'falha injetada'); END
        """)
        cursor = self.conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "falha injetada"):
            registrar_recebimentos_os(
                cursor, 501, "Cliente", [("PIX", 50), ("DINHEIRO", 75)], 125,
                "APROVACAO", "15/11/2026", operation_id=str(uuid.uuid4()),
            )
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 1)
        tabela_op = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operacoes_recebimento_os'"
        ).fetchone()
        if tabela_op:
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 0)

    def test_concorrencia_com_mesmo_uuid_grava_uma_unica_operacao(self):
        from core.financeiro.repository import registrar_recebimentos_os

        operation_id = str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as diretorio:
            caminho_db = str(Path(diretorio) / "concorrencia.db")
            setup = sqlite3.connect(caminho_db)
            setup.executescript("""
                CREATE TABLE fluxo_caixa (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, descricao TEXT,
                    tipo TEXT, valor REAL, categoria TEXT, metodo_pagamento TEXT
                );
            """)
            setup.close()

            def gravar():
                conn = sqlite3.connect(caminho_db, timeout=10)
                try:
                    cursor = conn.cursor()
                    cursor.execute("BEGIN IMMEDIATE")
                    resultado = registrar_recebimentos_os(
                        cursor, 700, "Cliente", [("PIX", 40)], 40,
                        "ENTREGA", "15/11/2026", operation_id=operation_id,
                    )
                    conn.commit()
                    return resultado
                finally:
                    conn.close()

            with ThreadPoolExecutor(max_workers=2) as executor:
                resultados = list(executor.map(lambda _n: gravar(), range(2)))
            ver = sqlite3.connect(caminho_db)
            self.assertEqual(sorted(resultados), [False, True])
            self.assertEqual(ver.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 1)
            self.assertEqual(ver.execute("SELECT COUNT(*) FROM operacoes_recebimento_os").fetchone()[0], 1)
            ver.close()

    def test_schema_antigo_recebe_somente_tabela_aditiva_e_preserva_historico(self):
        colunas_antes = [row[1] for row in self.conn.execute("PRAGMA table_info(fluxo_caixa)")]
        linha_historica = self.conn.execute("SELECT id, descricao, valor FROM fluxo_caixa").fetchone()
        self.salvar(395, pagamentos=[("PIX", 30)])
        colunas_depois = [row[1] for row in self.conn.execute("PRAGMA table_info(fluxo_caixa)")]
        self.assertEqual(colunas_depois, colunas_antes)
        self.assertEqual(self.conn.execute("SELECT id, descricao, valor FROM fluxo_caixa WHERE id=1").fetchone(), linha_historica)
        self.assertEqual(
            self.conn.execute("SELECT type FROM sqlite_master WHERE name='operacoes_recebimento_os'").fetchone(),
            ("table",),
        )
        self.assertEqual(obter_total_recebido_os(self.conn.cursor(), 501), 21000)
        self.assertEqual(
            self.conn.execute("SELECT sinal, saldo FROM orcamentos_aguardo WHERE id=501").fetchone(),
            (210.0, 185.0),
        )

    def test_cancelar_ou_fechar_confirmacao_nao_salva_aprovacao(self):
        import tela_os

        class JanelaSimulada:
            num_oc = 501

            def _selecionar_pagamento_simples(self, *_args, **_kwargs):
                return None

            def salvar_documento(self, **_kwargs):
                raise AssertionError("Não deveria salvar sem confirmação")

        with patch.object(tela_os, "calcular_saldo_pendente_por_recebimentos", return_value=215):
            for saida_dialogo in ("cancelar", "fechar"):
                with self.subTest(saida_dialogo=saida_dialogo):
                    tela_os.FrmOS.aprovar_os(JanelaSimulada(), 395, "Cliente")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fluxo_caixa").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
