# -*- coding: utf-8 -*-
"""Testes da leitura/preparação dos dados do REMETENTE para a Logística (Etapa 5D.1).

Utiliza banco SQLite temporário isolado; não executa migrations no banco real
e verifica explicitamente que a leitura não grava dados.
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import config

config.CAMINHO_LOG = os.path.join(tempfile.mkdtemp(prefix="log_rem_test_"), "teste.log")

from core.logistica.remetente import obter_dados_remetente

_DDL = """
CREATE TABLE IF NOT EXISTS dados_oficina (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    nome_oficina TEXT,
    cnpj_oficina TEXT,
    endereco_oficina TEXT,
    telefone_oficina TEXT,
    chave_pix TEXT,
    logo_path TEXT,
    logo_patrocinador_path TEXT
)
"""


class _BaseRemetente(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self._conns = []

        self.patcher = patch("core.logistica.remetente.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            self._conns.append(conn)
            return conn

        self._get_conn = _get_conn
        self.mock_get_db.side_effect = _get_conn

        # Configuração fiscal isolada: por padrão sem inscrição estadual.
        self.patcher_fiscal = patch("configuracao_fiscal.carregar_configuracao_fiscal")
        self.mock_fiscal = self.patcher_fiscal.start()
        self.mock_fiscal.return_value = SimpleNamespace(parametros_gerais={})

        with _get_conn() as conn:
            conn.execute(_DDL)
            conn.commit()

    def tearDown(self):
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        self.patcher.stop()
        self.patcher_fiscal.stop()
        try:
            os.remove(self.temp_db_path)
        except OSError:
            pass

    def _inserir(self, nome, cnpj, endereco, telefone):
        with self._get_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO dados_oficina "
                "(id, nome_oficina, cnpj_oficina, endereco_oficina, telefone_oficina) "
                "VALUES (1, ?, ?, ?, ?)",
                (nome, cnpj, endereco, telefone),
            )
            conn.commit()

    def _snapshot(self):
        with self._get_conn() as conn:
            return conn.execute(
                "SELECT nome_oficina, cnpj_oficina, endereco_oficina, telefone_oficina "
                "FROM dados_oficina WHERE id = 1"
            ).fetchone()


class TestRemetente(_BaseRemetente):
    def test_registro_completo(self):
        self._inserir("Oficina X", "46867029000176",
                      "Rua A, 10 - Centro", "1133334444")
        dados = obter_dados_remetente()
        self.assertIsNotNone(dados)
        self.assertEqual(dados["nome"], "Oficina X")
        self.assertEqual(dados["cpf_cnpj"], "46867029000176")
        self.assertEqual(dados["telefone"], "1133334444")
        self.assertEqual(dados["endereco_original"], "Rua A, 10 - Centro")
        self.assertEqual(dados["email"], "")
        # Endereço estruturado nunca é derivado do texto livre.
        self.assertEqual(dados["cep"], "")
        self.assertEqual(dados["rua"], "")
        self.assertEqual(dados["numero"], "")
        self.assertEqual(dados["bairro"], "")
        self.assertEqual(dados["cidade"], "")
        self.assertEqual(dados["estado"], "")
        self.assertEqual(dados["complemento"], "")
        # Faltam os campos estruturados obrigatórios.
        self.assertFalse(dados["pronto_para_cotacao"])
        for rotulo in ("CEP", "Rua", "Número", "Bairro", "Cidade", "Estado", "E-mail"):
            self.assertIn(rotulo, dados["campos_pendentes"])

    def test_campos_parcialmente_preenchidos(self):
        self._inserir("Oficina Y", "", "", "")
        dados = obter_dados_remetente()
        self.assertIsNotNone(dados)
        self.assertEqual(dados["nome"], "Oficina Y")
        self.assertEqual(dados["cpf_cnpj"], "")
        self.assertEqual(dados["telefone"], "")
        self.assertEqual(dados["endereco_original"], "")
        self.assertIn("Telefone", dados["campos_pendentes"])
        self.assertFalse(dados["pronto_para_cotacao"])

    def test_ausencia_de_registro(self):
        # Tabela existe, mas nenhum id=1 foi inserido.
        dados = obter_dados_remetente()
        self.assertIsNone(dados)
        # Não cria registro automaticamente.
        snapshot = self._snapshot()
        self.assertIsNone(snapshot)

    def test_endereco_livre_preservado(self):
        texto = "  Av. Muito Longa, 123, Sala 4, Bloco B \n  "
        self._inserir("Oficina Z", "000", texto, "11")
        dados = obter_dados_remetente()
        # Preserva integralmente (apenas strip das bordas), sem interpretar.
        self.assertEqual(dados["endereco_original"], "Av. Muito Longa, 123, Sala 4, Bloco B")
        self.assertEqual(dados["rua"], "")
        self.assertEqual(dados["numero"], "")

    def test_email_ausente(self):
        self._inserir("Oficina W", "111", "Rua B", "222")
        dados = obter_dados_remetente()
        self.assertEqual(dados["email"], "")
        self.assertIn("E-mail", dados["campos_pendentes"])

    def test_cep_e_estruturado_ausentes(self):
        self._inserir("Oficina V", "333", "Rua C", "444")
        dados = obter_dados_remetente()
        for campo in ("cep", "rua", "numero", "complemento", "bairro", "cidade", "estado"):
            self.assertEqual(dados[campo], "")
        for rotulo in ("CEP", "Rua", "Número", "Bairro", "Cidade", "Estado"):
            self.assertIn(rotulo, dados["campos_pendentes"])

    def test_pronto_para_cotacao_quando_completo(self):
        # Mesmo sem fonte estruturada, simulamos pendências resolvidas via modelo.
        from core.logistica.remetente import _montar_view_model

        vm = _montar_view_model({
            "nome_oficina": "Oficina",
            "cnpj_oficina": "x",
            "endereco_oficina": "Rua",
            "telefone_oficina": "11",
        })
        vm.update({
            "cep": "01000-000", "rua": "Rua", "numero": "1",
            "bairro": "Centro", "cidade": "SP", "estado": "SP",
        })
        # Recalcula pendências/pronto com o mesmo critério.
        from core.logistica.remetente import _CAMPOS_OBRIGATORIOS, _ROTULOS

        vm["campos_pendentes"] = [
            _ROTULOS[c] for c in _CAMPOS_OBRIGATORIOS if not vm[c]
        ]
        if not vm["email"]:
            vm["campos_pendentes"].append(_ROTULOS["email"])
        vm["pronto_para_cotacao"] = not any(
            not vm[c] for c in _CAMPOS_OBRIGATORIOS
        )
        self.assertTrue(vm["pronto_para_cotacao"])

    def test_nenhuma_escrita_no_banco(self):
        self._inserir("Oficina Fixa", "999", "Endereco", "888")
        antes = self._snapshot()
        obter_dados_remetente()
        depois = self._snapshot()
        self.assertEqual(antes, depois)

    def test_erro_de_leitura_sem_dados_ficticios(self):
        self.mock_get_db.side_effect = sqlite3.OperationalError("falha")
        dados = obter_dados_remetente()
        self.assertIsNone(dados)

    def test_inscricao_estadual_existente(self):
        self._inserir("Oficina IE", "111", "Rua", "222")
        self.mock_fiscal.return_value = SimpleNamespace(
            parametros_gerais={"emitente_ie": "1234567"}
        )
        dados = obter_dados_remetente()
        self.assertEqual(dados["inscricao_estadual"], "1234567")
        self.assertNotIn("Inscrição Estadual", dados["campos_pendentes"])

    def test_inscricao_estadual_vazia(self):
        self._inserir("Oficina IE", "111", "Rua", "222")
        dados = obter_dados_remetente()
        self.assertEqual(dados["inscricao_estadual"], "")
        self.assertIn("Inscrição Estadual", dados["campos_pendentes"])

    def test_configuracao_fiscal_indisponivel(self):
        self._inserir("Oficina IE", "111", "Rua", "222")
        self.mock_fiscal.side_effect = RuntimeError("indisponivel")
        dados = obter_dados_remetente()
        self.assertEqual(dados["inscricao_estadual"], "")
        self.assertIn("Inscrição Estadual", dados["campos_pendentes"])

    def test_erro_de_leitura_da_configuracao_fiscal(self):
        self._inserir("Oficina IE", "111", "Rua", "222")
        self.mock_fiscal.side_effect = sqlite3.OperationalError("falha")
        dados = obter_dados_remetente()
        self.assertEqual(dados["inscricao_estadual"], "")

    def test_preserva_campos_anteriores(self):
        self._inserir("Oficina P", "52998224725", "Endereco Original", "888")
        self.mock_fiscal.return_value = SimpleNamespace(
            parametros_gerais={"emitente_ie": "IE-1"}
        )
        dados = obter_dados_remetente()
        self.assertEqual(dados["nome"], "Oficina P")
        self.assertEqual(dados["cpf_cnpj"], "52998224725")
        self.assertEqual(dados["endereco_original"], "Endereco Original")
        self.assertEqual(dados["telefone"], "888")
        self.assertEqual(dados["inscricao_estadual"], "IE-1")
        # IE encontrada não torna o remetente pronto (endereço estruturado ausente).
        self.assertFalse(dados["pronto_para_cotacao"])


class TestRemetenteLogisticaDoc(_BaseRemetente):
    """Documento independente da Logística (Etapa 5D.5.2B)."""

    _DDL_LOG = """
    CREATE TABLE IF NOT EXISTS dados_oficina (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        nome_oficina TEXT,
        cnpj_oficina TEXT,
        endereco_oficina TEXT,
        telefone_oficina TEXT,
        chave_pix TEXT,
        logo_path TEXT,
        logo_patrocinador_path TEXT,
        logistica_documento_tipo TEXT,
        logistica_documento_numero TEXT
    )
    """

    def setUp(self):
        super().setUp()
        with self._get_conn() as conn:
            conn.execute("DROP TABLE IF EXISTS dados_oficina")
            conn.execute(self._DDL_LOG)
            conn.commit()

    def _inserir_log(self, nome, cnpj, tipo, numero):
        with self._get_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO dados_oficina "
                "(id, nome_oficina, cnpj_oficina, endereco_oficina, telefone_oficina, "
                "logistica_documento_tipo, logistica_documento_numero) "
                "VALUES (1, ?, ?, '', '', ?, ?)",
                (nome, cnpj, tipo, numero),
            )
            conn.commit()

    def test_cnpj_geral_cpf_logistico(self):
        self._inserir_log("Oficina", "46867029000176", "CPF", "52998224725")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj"], "52998224725")
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")
        self.assertFalse(dados["documento_inconsistente"])

    def test_cnpj_geral_cnpj_logistico(self):
        self._inserir_log("Oficina", "46867029000176", "CNPJ", "46867029000176")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj_tipo"], "CNPJ")
        self.assertEqual(dados["cpf_cnpj"], "46867029000176")

    def test_sem_cnpj_geral_cpf(self):
        self._inserir_log("Oficina", "", "CPF", "52998224725")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj"], "52998224725")
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")

    def test_escolha_logistica_prevalece(self):
        self._inserir_log("Oficina", "46867029000176", "CPF", "52998224725")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj"], "52998224725")
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")

    def test_inconsistente_tipo_x_digito(self):
        self._inserir_log("Oficina", "", "CPF", "123")
        dados = obter_dados_remetente()
        self.assertTrue(dados["documento_inconsistente"])
        self.assertIn("Documento", dados["campos_pendentes"])

    def test_numero_sem_tipo(self):
        self._inserir_log("Oficina", "", "", "52998224725")
        dados = obter_dados_remetente()
        self.assertTrue(dados["documento_inconsistente"])
        self.assertEqual(dados["cpf_cnpj_tipo"], "")

    def test_tipo_sem_numero(self):
        self._inserir_log("Oficina", "46867029000176", "CNPJ", "")
        dados = obter_dados_remetente()
        self.assertTrue(dados["documento_inconsistente"])
        self.assertEqual(dados["cpf_cnpj"], "")

    def test_documento_vazio(self):
        self._inserir_log("Oficina", "", "", "")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj"], "")
        self.assertIn("Documento", dados["campos_pendentes"])

    def test_cpf_valido(self):
        self._inserir_log("Oficina", "", "CPF", "52998224725")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")
        self.assertFalse(dados["documento_inconsistente"])
        self.assertNotIn("Documento", dados["campos_pendentes"])

    def test_cpf_digito_invalido(self):
        self._inserir_log("Oficina", "", "CPF", "52998224724")
        dados = obter_dados_remetente()
        self.assertTrue(dados["documento_inconsistente"])
        self.assertIn("Documento", dados["campos_pendentes"])

    def test_cnpj_valido(self):
        self._inserir_log("Oficina", "", "CNPJ", "46867029000176")
        dados = obter_dados_remetente()
        self.assertFalse(dados["documento_inconsistente"])

    def test_cnpj_digito_invalido(self):
        self._inserir_log("Oficina", "", "CNPJ", "46867029000177")
        dados = obter_dados_remetente()
        self.assertTrue(dados["documento_inconsistente"])

    def test_tipo_desconhecido(self):
        self._inserir_log("Oficina", "", "RG", "123456789")
        dados = obter_dados_remetente()
        self.assertTrue(dados["documento_inconsistente"])
        self.assertIn("Documento", dados["campos_pendentes"])

    def test_formatacao_aceita(self):
        self._inserir_log("Oficina", "", "CPF", "529.982.247-25")
        dados = obter_dados_remetente()
        self.assertFalse(dados["documento_inconsistente"])
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")

    def test_cnpj_formatado(self):
        self._inserir_log("Oficina", "", "CNPJ", "46.867.029/0001-76")
        dados = obter_dados_remetente()
        self.assertFalse(dados["documento_inconsistente"])

    def test_ie_ausente_nao_bloqueia(self):
        self._inserir_log("Oficina", "46867029000176", "CNPJ", "46867029000176")
        self.mock_fiscal.return_value = SimpleNamespace(parametros_gerais={})
        dados = obter_dados_remetente()
        self.assertEqual(dados["inscricao_estadual"], "")
        # IE ausente não torna o documento inválido.
        self.assertFalse(dados["documento_inconsistente"])

    def test_nenhuma_escrita(self):
        self._inserir_log("Oficina", "46867029000176", "CPF", "52998224725")
        antes = self._snapshot()
        obter_dados_remetente()
        self.assertEqual(antes, self._snapshot())

    def test_atualizacao_geral_preserva_logistica(self):
        self._inserir_log("Oficina", "46867029000176", "CPF", "52998224725")
        # Simula salvamento geral (INSERT OR REPLACE preservando colunas logísticas).
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE dados_oficina SET nome_oficina = 'Nova', cnpj_oficina = ? WHERE id = 1",
                ("46867029000176",),
            )
            conn.commit()
        dados = obter_dados_remetente()
        self.assertEqual(dados["nome"], "Nova")
        self.assertEqual(dados["cpf_cnpj"], "52998224725")
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")


class TestRemetenteAntigo(_BaseRemetente):
    """Compatibilidade: banco antigo sem colunas logísticas (fallback)."""

    def test_fallback_cnpj_legado(self):
        # setUp cria tabela antiga (sem colunas logísticas).
        self._inserir("Oficina Antiga", "46867029000176", "Rua", "11")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj"], "46867029000176")
        self.assertEqual(dados["cpf_cnpj_tipo"], "CNPJ")
        self.assertFalse(dados["documento_inconsistente"])

    def test_fallback_cpf_legado(self):
        self._inserir("Oficina Antiga", "52998224725", "Rua", "11")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")

    def test_fallback_cpf_invalido(self):
        self._inserir("Oficina Antiga", "52998224724", "Rua", "11")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj_tipo"], "CPF")
        self.assertTrue(dados["documento_inconsistente"])
        self.assertIn("Documento", dados["campos_pendentes"])

    def test_fallback_cnpj_invalido(self):
        self._inserir("Oficina Antiga", "46867029000177", "Rua", "11")
        dados = obter_dados_remetente()
        self.assertEqual(dados["cpf_cnpj_tipo"], "CNPJ")
        self.assertTrue(dados["documento_inconsistente"])


if __name__ == "__main__":
    unittest.main()