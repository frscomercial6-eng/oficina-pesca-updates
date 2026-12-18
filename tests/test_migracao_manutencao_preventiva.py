"""Testes isolados da migração de manutenção preventiva para bases antigas.

Não toca em dados reais; usa banco SQLite em memória.
"""

import json
import sqlite3
import sys
import os
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
import core.os_repository as repo_module
from core.os_service import calcular_proxima_revisao_mp  # noqa: E402


def _criar_banco_teste():
    """Cria banco em memória com schema completo para testes."""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        """
        CREATE TABLE configuracoes (
            chave TEXT PRIMARY KEY,
            valor TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE orcamentos_aguardo (
            id INTEGER PRIMARY KEY,
            cliente TEXT,
            telefone_cliente_whatsapp TEXT,
            equipamento TEXT,
            defeito TEXT,
            resumo_equipamento_defeito TEXT,
            valor_total REAL,
            sinal REAL,
            saldo REAL,
            status TEXT,
            data TEXT,
            itens_detalhes TEXT,
            dados_adicionais TEXT,
            status_entrega TEXT,
            data_finalizacao TEXT,
            data_entrega TEXT,
            manutencao_preventiva TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE historico_os (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            os_id INTEGER NOT NULL,
            status_anterior TEXT,
            status_novo TEXT NOT NULL,
            acao TEXT NOT NULL,
            usuario TEXT,
            data_hora TEXT NOT NULL,
            detalhes TEXT,
            dados_adicionais_copia TEXT,
            manutencao_preventiva_copia TEXT
        )
        """
    )
    return conn


def _inserir_os(conn, os_id, status="FINALIZADO", data_finalizacao="18/11/2026",
                 mp_json=None, cliente="CLIENTE TESTE"):
    """Insere uma O.S. de teste no banco."""
    conn.execute(
        """
        INSERT INTO orcamentos_aguardo
        (id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
         resumo_equipamento_defeito, valor_total, sinal, saldo, status, data,
         itens_detalhes, dados_adicionais, status_entrega, data_finalizacao,
         data_entrega, manutencao_preventiva)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            os_id, cliente, "11999999999", "CARRETILHA", "TRAVA",
            "CARRETILHA - TRAVA", 100.0, 50.0, 50.0, status, "18/11/2026",
            json.dumps([["M.O", "1", "100.00", "100.00", "ATIVO"]]),
            json.dumps({"modo_os_por_cliente": True}),
            "PENDENTE", data_finalizacao, None, mp_json,
        ),
    )
    conn.commit()


class TestMigracaoManutencaoPreventiva:
    """Testes da função migrar_manutencao_preventiva_bases_antigas."""

    def setup_method(self):
        self.conn = _criar_banco_teste()

    def teardown_method(self):
        self.conn.close()

    @contextmanager
    def conexao_teste(self):
        """Context manager que retorna a conexão de teste."""
        try:
            yield self.conn
        except Exception:
            self.conn.rollback()
            raise

    # ============================================================
    # Testes para O.S. FINALIZADA
    # ============================================================

    def test_migracao_os_finalizada_sem_mp_cria_revisao_6_meses(self):
        """O.S. FINALIZADA com data válida e sem MP deve receber revisão em 6 meses."""
        _inserir_os(self.conn, 1001, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1
        assert resultado["ignorados"] == 0
        assert resultado["erros"] == 0
        assert resultado["motivo"] == "sucesso"

        # Verifica se a MP foi criada corretamente
        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1001"
        ).fetchone()[0]
        mp = json.loads(mp_raw)

        assert mp["manutencao"]["tipo_intervalo"] == "6_meses"
        assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"
        assert mp["manutencao"]["data_hora_finalizacao"] is not None

    def test_migracao_os_finalizada_data_vazio_deve_ser_ignorada(self):
        """O.S. FINALIZADA com data_finalizacao = 'Vazio' deve ser ignorada."""
        _inserir_os(self.conn, 1002, status="FINALIZADO", data_finalizacao="Vazio", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["ignorados"] == 0
        assert resultado["erros"] == 0

    def test_migracao_os_finalizada_data_invalida_deve_ser_ignorada(self):
        """O.S. FINALIZADA com data_finalizacao inválida deve ser ignorada pelo cálculo."""
        _inserir_os(self.conn, 1003, status="FINALIZADO", data_finalizacao="data-invalida", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        # A query filtra apenas 'VAZIO'/'Vazio'/'', mas calcular_proxima_revisao_mp
        # retorna None para data inválida, então deve ser ignorada
        assert resultado["processados"] == 0
        assert resultado["erros"] == 0

    def test_migracao_os_finalizada_com_proxima_revisao_ja_cadastrada_deve_preservar(self):
        """O.S. FINALIZADA com próxima revisão já cadastrada deve ser preservada."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "12_meses",
                "meses": None,
                "data_hora_finalizacao": "2026-11-18 09:37:33",
                "proxima_revisao": "18/11/2027"
            }
        })
        _inserir_os(self.conn, 1004, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["ignorados"] == 1
        assert resultado["erros"] == 0

        # Verifica que a MP original foi preservada
        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1004"
        ).fetchone()[0]
        mp = json.loads(mp_raw)
        assert mp["manutencao"]["proxima_revisao"] == "18/11/2027"
        assert mp["manutencao"]["tipo_intervalo"] == "12_meses"

    def test_migracao_finalizada_preserva_informacoes_aprovacao_existente(self):
        """O.S. FINALIZADA com JSON de aprovação existente deve manter essas informações."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "6_meses",
                "meses": None
                # Sem data_hora_finalizacao e proxima_revisao
            }
        })
        _inserir_os(self.conn, 1005, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1
        assert resultado["erros"] == 0

        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1005"
        ).fetchone()[0]
        mp = json.loads(mp_raw)

        assert mp["aprovacao"]["data_hora"] == "2026-11-18 09:36:17"
        assert mp["aprovacao"]["canal"] == "whatsapp"
        assert mp["manutencao"]["tipo_intervalo"] == "6_meses"
        assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"
        assert mp["manutencao"]["data_hora_finalizacao"] is not None

    def test_migracao_finalizada_preserva_data_hora_existente(self):
        """O.S. FINALIZADA sem proxima_revisao deve preservar data_hora_finalizacao."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "6_meses",
                "meses": None,
                "data_hora_finalizacao": "2026-11-18 09:37:33",
            },
        })
        _inserir_os(self.conn, 1010, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1
        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1010"
        ).fetchone()[0]
        mp = json.loads(mp_raw)
        assert mp["manutencao"]["data_hora_finalizacao"] == "2026-11-18 09:37:33"
        assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"

    def test_migracao_finalizada_preenche_data_hora_com_data_historica(self):
        """Sem data_hora_finalizacao, a migração usa a data histórica, não a atual."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "6_meses",
                "meses": None,
            },
        })
        _inserir_os(self.conn, 1011, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1
        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1011"
        ).fetchone()[0]
        mp = json.loads(mp_raw)
        assert mp["manutencao"]["data_hora_finalizacao"] == "2026-11-18 00:00:00"
        assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"

    def test_migracao_finalizada_com_tipo_intervalo_personalizado(self):
        """O.S. FINALIZADA com tipo_intervalo personalizado deve usar o valor definido."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "personalizado",
                "meses": 9
            }
        })
        _inserir_os(self.conn, 1006, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1

        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1006"
        ).fetchone()[0]
        mp = json.loads(mp_raw)
        assert mp["manutencao"]["tipo_intervalo"] == "personalizado"
        assert mp["manutencao"]["meses"] == 9
        assert mp["manutencao"]["proxima_revisao"] == "18/08/2027"

    def test_migracao_finalizada_sem_intervalo_define_padrao_6_meses(self):
        """O.S. FINALIZADA com MP mas sem tipo_intervalo deve receber padrão 6 meses."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                # Sem tipo_intervalo
            }
        })
        _inserir_os(self.conn, 1007, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1

        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1007"
        ).fetchone()[0]
        mp = json.loads(mp_raw)
        assert mp["manutencao"]["tipo_intervalo"] == "6_meses"
        assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"

    # ============================================================
    # Testes para O.S. NÃO FINALIZADA (ABERTAS)
    # ============================================================

    def test_migracao_os_aberta_deve_ser_ignorada(self):
        """O.S. com status ABERTA (ORÇAMENTO) deve ser ignorada."""
        _inserir_os(self.conn, 1008, status="ORÇAMENTO", data_finalizacao="18/11/2026", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["ignorados"] == 0
        assert resultado["erros"] == 0

    def test_migracao_os_reprovada_deve_ser_ignorada(self):
        """O.S. REPROVADA deve ser ignorada."""
        _inserir_os(self.conn, 1009, status="REPROVADO", data_finalizacao="18/11/2026", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["ignorados"] == 0
        assert resultado["erros"] == 0

    # ============================================================
    # Testes para O.S. APROVADA / EM ANDAMENTO (abertas aprovadas)
    # ============================================================

    def test_migracao_os_aprovada_sem_aprovacao_registrada_deve_ser_ignorada(self):
        """O.S. APROVADA mas SEM dados de aprovação no JSON deve ser ignorada."""
        # MP vazia ou sem chave "aprovacao"
        mp_existente = json.dumps({
            "manutencao": {
                "tipo_intervalo": "6_meses"
            }
        })
        _inserir_os(self.conn, 1010, status="APROVADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["ignorados"] >= 0  # ignorada por não ter aprovação
        assert resultado["erros"] == 0

    def test_migracao_os_aprovada_com_aprovacao_sem_intervalo_recebe_padrao_6_meses(self):
        """O.S. APROVADA com aprovação registrada mas sem tipo_intervalo deve receber 6 meses padrão."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                # Sem tipo_intervalo
            }
        })
        _inserir_os(self.conn, 1011, status="APROVADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1
        assert resultado["erros"] == 0

        # Verifica que tipo_intervalo foi definido como 6_meses
        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1011"
        ).fetchone()[0]
        mp = json.loads(mp_raw)

        assert mp["manutencao"]["tipo_intervalo"] == "6_meses"
        # NÃO deve ter proxima_revisao (será calculada na finalização)
        assert mp["manutencao"].get("proxima_revisao") is None
        # Aprovação deve ser preservada
        assert mp["aprovacao"]["data_hora"] == "2026-11-18 09:36:17"
        assert mp["aprovacao"]["canal"] == "whatsapp"

    def test_migracao_os_em_andamento_com_aprovacao_sem_intervalo_recebe_padrao(self):
        """O.S. EM ANDAMENTO com aprovação registrada mas sem tipo_intervalo deve receber 6 meses padrão."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "presencial"},
            "manutencao": {}
        })
        _inserir_os(self.conn, 1012, status="EM ANDAMENTO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1
        assert resultado["erros"] == 0

        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1012"
        ).fetchone()[0]
        mp = json.loads(mp_raw)

        assert mp["manutencao"]["tipo_intervalo"] == "6_meses"
        assert mp["manutencao"].get("proxima_revisao") is None
        assert mp["aprovacao"]["canal"] == "presencial"

    def test_migracao_os_aprovada_com_intervalo_ja_definido_deve_ser_ignorada(self):
        """O.S. APROVADA com tipo_intervalo já definido deve ser ignorada (não alterada)."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {
                "tipo_intervalo": "3_meses",
                "meses": None
            }
        })
        _inserir_os(self.conn, 1013, status="APROVADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["ignorados"] == 1
        assert resultado["erros"] == 0

        # Verifica que não foi alterada
        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1013"
        ).fetchone()[0]
        mp = json.loads(mp_raw)
        assert mp["manutencao"]["tipo_intervalo"] == "3_meses"

    def test_migracao_os_aprovada_sem_mp_criada_do_zero_deve_ser_ignorada(self):
        """O.S. APROVADA sem MP nenhuma (NULL) deve ser ignorada - não cria MP do zero."""
        _inserir_os(self.conn, 1014, status="APROVADO", data_finalizacao="18/11/2026", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["ignorados"] >= 0
        assert resultado["erros"] == 0

        # Verifica que MP continua NULL
        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1014"
        ).fetchone()[0]
        assert mp_raw is None or mp_raw == ""

    # ============================================================
    # Testes de proteção e idempotência
    # ============================================================

    def test_migracao_execucao_repetida_nao_duplica(self):
        """Execução repetida não deve duplicar nem alterar indevidamente o cronograma."""
        _inserir_os(self.conn, 1015, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                # Primeira execução
                resultado1 = repo_module.migrar_manutencao_preventiva_bases_antigas()
                # Segunda execução
                resultado2 = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado1["processados"] == 1
        assert resultado1["motivo"] == "sucesso"
        assert resultado2["processados"] == 0
        assert resultado2["motivo"] == "ja_executado"

        mp_raw = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1015"
        ).fetchone()[0]
        mp = json.loads(mp_raw)
        assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"

    def test_migracao_erro_durante_processamento_rollback(self):
        """Erro durante a migração não deve deixar alterações parciais nem marcar como concluída."""
        _inserir_os(self.conn, 1016, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=None)
        _inserir_os(self.conn, 1017, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=None)

        original_registrar = repo_module.registrar_historico_os

        def mock_registrar_com_erro(*args, **kwargs):
            if args[0] == 1017:
                raise Exception("Erro simulado no histórico")
            return original_registrar(*args, **kwargs)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                with patch.object(repo_module, "registrar_historico_os", mock_registrar_com_erro):
                    resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 0
        assert resultado["erros"] >= 1
        assert resultado["motivo"] == "falha_com_rollback"

        flag = self.conn.execute("SELECT valor FROM configuracoes WHERE chave = 'mp_migration_v1'").fetchone()
        assert flag is None or flag[0] != "1"

    def test_migracao_rollback_historico_tambem_desfeito(self):
        """Rollback deve desfazer tanto alteração preventiva quanto evento MP_MIGRACAO no histórico."""
        _inserir_os(self.conn, 1021, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=None)
        _inserir_os(self.conn, 1022, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=None)

        original_registrar = repo_module.registrar_historico_os

        def mock_registrar_com_erro(*args, **kwargs):
            # Falha no registro do histórico da SEGUNDA O.S.
            if args[0] == 1022:
                raise Exception("Erro simulado no histórico")
            return original_registrar(*args, **kwargs)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                with patch.object(repo_module, "registrar_historico_os", mock_registrar_com_erro):
                    resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        # Migração falhou totalmente
        assert resultado["processados"] == 0
        assert resultado["erros"] >= 1
        assert resultado["motivo"] == "falha_com_rollback"

        # Flag não marcada
        flag = self.conn.execute("SELECT valor FROM configuracoes WHERE chave = 'mp_migration_v1'").fetchone()
        assert flag is None or flag[0] != "1"

        # Verifica que a PRIMEIRA O.S. também não foi alterada (rollback total)
        mp_1021 = self.conn.execute(
            "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1021"
        ).fetchone()[0]
        assert mp_1021 is None or mp_1021 == ""

        # Verifica que NENHUM evento MP_MIGRACAO permaneceu no histórico
        hist_count = self.conn.execute(
            "SELECT COUNT(*) FROM historico_os WHERE acao = 'MP_MIGRACAO'"
        ).fetchone()[0]
        assert hist_count == 0, f"Esperava 0 eventos MP_MIGRACAO no histórico, encontrou {hist_count}"

    def test_migracao_base_antiga_sem_colunas_comportamento_seguro(self):
        """Base antiga sem manutencao_preventiva: a migração adiciona a coluna."""
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)")
        conn.execute(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY,
                cliente TEXT,
                status TEXT,
                data_finalizacao TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE historico_os (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                os_id INTEGER NOT NULL,
                status_anterior TEXT,
                status_novo TEXT NOT NULL,
                acao TEXT NOT NULL,
                usuario TEXT,
                data_hora TEXT NOT NULL,
                detalhes TEXT,
                dados_adicionais_copia TEXT,
                manutencao_preventiva_copia TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO orcamentos_aguardo "
            "(id, cliente, status, data_finalizacao) "
            "VALUES (1018, 'CLIENTE', 'FINALIZADO', '18/11/2026')"
        )
        conn.commit()

        @contextmanager
        def conexao_antiga():
            try:
                yield conn
            except Exception:
                conn.rollback()
                raise

        try:
            with patch.object(repo_module, "get_db_connection", conexao_antiga):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

            assert resultado["processados"] == 1
            assert resultado["erros"] == 0
            assert resultado["motivo"] == "sucesso"

            colunas = {row[1] for row in conn.execute("PRAGMA table_info(orcamentos_aguardo)")}
            assert "manutencao_preventiva" in colunas

            mp_raw = conn.execute(
                "SELECT manutencao_preventiva FROM orcamentos_aguardo WHERE id = 1018"
            ).fetchone()[0]
            mp = json.loads(mp_raw)
            assert mp["manutencao"]["proxima_revisao"] == "18/05/2027"

            hist = conn.execute(
                "SELECT acao FROM historico_os WHERE os_id = 1018"
            ).fetchone()
            assert hist is not None and hist[0] == "MP_MIGRACAO"
        finally:
            conn.close()

    def test_migracao_registra_historico_os_finalizada(self):
        """Verifica se a migração registra no historico_os para O.S. FINALIZADA."""
        _inserir_os(self.conn, 1019, status="FINALIZADO", data_finalizacao="18/11/2026", mp_json=None)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1

        hist = self.conn.execute(
            "SELECT acao, detalhes, manutencao_preventiva_copia FROM historico_os WHERE os_id = 1019"
        ).fetchone()
        assert hist is not None
        assert hist[0] == "MP_MIGRACAO"
        assert "Migração automática" in hist[1]
        assert "6_meses" in hist[1]
        mp_hist = json.loads(hist[2])
        assert mp_hist["manutencao"]["proxima_revisao"] == "18/05/2027"

    def test_migracao_registra_historico_os_aprovada(self):
        """Verifica se a migração registra no historico_os para O.S. APROVADA."""
        mp_existente = json.dumps({
            "aprovacao": {"data_hora": "2026-11-18 09:36:17", "canal": "whatsapp"},
            "manutencao": {}
        })
        _inserir_os(self.conn, 1020, status="APROVADO", data_finalizacao="18/11/2026", mp_json=mp_existente)

        with patch.object(repo_module, "get_db_connection", self.conexao_teste):
            with patch.object(repo_module, "garantir_colunas_orcamentos_aguardo", lambda: None):
                resultado = repo_module.migrar_manutencao_preventiva_bases_antigas()

        assert resultado["processados"] == 1

        hist = self.conn.execute(
            "SELECT acao, detalhes FROM historico_os WHERE os_id = 1020"
        ).fetchone()
        assert hist is not None
        assert hist[0] == "MP_MIGRACAO"
        assert "intervalo padrão aplicado" in hist[1]
        assert "6 meses" in hist[1]


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])