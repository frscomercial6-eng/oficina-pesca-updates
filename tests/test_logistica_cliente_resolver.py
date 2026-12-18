# -*- coding: utf-8 -*-
"""Testes do resolvedor seguro de clientes da Logística (Etapa 5C.2).

Utiliza SQLite temporário isolado; não acessa nem modifica o banco real.
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.cliente_resolver import resolver_cliente_logistica

_CAMPOS = (
    "id", "nome", "telefone", "email", "cpf_cnpj", "cpf_cnpj_normalizado",
    "cep", "rua", "numero", "bairro", "cidade", "estado", "data_cadastro",
)


class TestClienteResolver(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self._conns = []

        self.patcher = patch("core.logistica.cliente_resolver.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            self._conns.append(conn)
            return conn

        self.mock_get_db.side_effect = _get_conn

        with _get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE clientes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT, telefone TEXT, email TEXT, cpf_cnpj TEXT,
                    cpf_cnpj_normalizado TEXT, cep TEXT, rua TEXT, numero TEXT,
                    bairro TEXT, cidade TEXT, estado TEXT, data_cadastro TEXT
                )
                """
            )
            conn.commit()

    def tearDown(self):
        self.patcher.stop()
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        os.remove(self.temp_db_path)

    def _inserir(self, **campos):
        base = {c: None for c in _CAMPOS}
        base.update(campos)
        colunas = list(base.keys())
        placeholders = ", ".join(["?"] * len(colunas))
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                f"INSERT INTO clientes ({', '.join(colunas)}) VALUES ({placeholders})",
                tuple(base[c] for c in colunas),
            )
            conn.commit()
            return cur.lastrowid

    def _snapshot(self):
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT {', '.join(_CAMPOS)} FROM clientes ORDER BY id")
            return cur.fetchall()

    # 1. Correspondência única por telefone e nome.
    def test_unico_por_telefone_e_nome(self):
        self._inserir(nome="João Silva", telefone="(11) 99999-0000")
        r = resolver_cliente_logistica(nome="joão silva", telefone="11999990000")
        self.assertEqual(r["status"], "ENCONTRADO")
        self.assertEqual(r["cliente"]["nome"], "João Silva")
        self.assertEqual(r["candidatos"], [r["cliente"]])

    # 2. Telefone com formatação diferente, mesmos dígitos.
    def test_telefone_formatacao_diferente(self):
        self._inserir(nome="Maria Souza", telefone="11999990001")
        r = resolver_cliente_logistica(nome="MARIA SOUZA", telefone="(11) 9 9999-0001")
        self.assertEqual(r["status"], "ENCONTRADO")

    # 3. Mesmo telefone, nome divergente => AMBIGUO.
    def test_telefone_casa_nome_diverge(self):
        self._inserir(nome="Pedro Lima", telefone="11999990002")
        r = resolver_cliente_logistica(nome="Pedro Alves", telefone="11999990002")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertTrue(r["candidatos"])

    # 4. Mesmo nome, telefones diferentes => AMBIGUO.
    def test_mesmo_nome_telefones_diferentes(self):
        self._inserir(nome="Ana Costa", telefone="11999990003")
        self._inserir(nome="Ana Costa", telefone="11999990004")
        r = resolver_cliente_logistica(nome="Ana Costa", telefone="11999990003")
        self.assertEqual(r["status"], "AMBIGUO")

    # 5. Mais de um cadastro com mesmo telefone e nome => AMBIGUO.
    def test_duplicado_telefone_e_nome(self):
        self._inserir(nome="Carlos Dias", telefone="11999990005")
        self._inserir(nome="Carlos Dias", telefone="11999990005")
        r = resolver_cliente_logistica(nome="Carlos Dias", telefone="11999990005")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 2)

    # 6. Nome isolado com um candidato => AMBIGUO.
    def test_nome_isolado_um_candidato(self):
        self._inserir(nome="Beatriz Melo", telefone="11999990006")
        r = resolver_cliente_logistica(nome="Beatriz Melo")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 1)

    # 7. Nome isolado com vários candidatos => AMBIGUO.
    def test_nome_isolado_varios(self):
        self._inserir(nome="Lucas Rocha", telefone="11999990007")
        self._inserir(nome="Lucas Rocha", telefone="11999990008")
        r = resolver_cliente_logistica(nome="Lucas Rocha")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 2)

    # 8. Nome sem candidatos => NAO_ENCONTRADO.
    def test_nome_sem_candidatos(self):
        self._inserir(nome="Outro", telefone="11999990009")
        r = resolver_cliente_logistica(nome="Inexistente")
        self.assertEqual(r["status"], "NAO_ENCONTRADO")
        self.assertEqual(r["candidatos"], [])

    # 9. Documento correspondente único => ENCONTRADO.
    def test_documento_unico(self):
        self._inserir(nome="Fulano", cpf_cnpj="123.456.789-09",
                      cpf_cnpj_normalizado="12345678909")
        r = resolver_cliente_logistica(cpf_cnpj="123.456.789-09")
        self.assertEqual(r["status"], "ENCONTRADO")
        self.assertEqual(r["cliente"]["nome"], "Fulano")
        # Documento mascarado.
        self.assertNotIn("12345678909", r["cliente"]["cpf_cnpj"])
        self.assertTrue(r["cliente"]["cpf_cnpj"].endswith("09"))

    # 10. Documento com múltiplos resultados => AMBIGUO.
    def test_documento_multiplo(self):
        self._inserir(nome="A", cpf_cnpj_normalizado="98765432100")
        self._inserir(nome="B", cpf_cnpj_normalizado="98765432100")
        r = resolver_cliente_logistica(cpf_cnpj="98765432100")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 2)

    # 11. Documento ausente ou vazio (não informado) => outra regra.
    def test_documento_vazio_nao_informado(self):
        self._inserir(nome="Sem Doc", telefone="11999990010")
        r = resolver_cliente_logistica(nome="Sem Doc", telefone="11999990010", cpf_cnpj="")
        self.assertEqual(r["status"], "ENCONTRADO")

    # 12. Dados insuficientes => DADOS_INSUFICIENTES (sem consultar).
    def test_dados_insuficientes(self):
        self.mock_get_db.side_effect = AssertionError("não deve consultar")
        r = resolver_cliente_logistica()
        self.assertEqual(r["status"], "DADOS_INSUFICIENTES")

    # 13. Falha de conexão => ERRO_CONSULTA.
    def test_falha_conexao(self):
        self.mock_get_db.side_effect = sqlite3.OperationalError("falha")
        r = resolver_cliente_logistica(nome="X", telefone="1")
        self.assertEqual(r["status"], "ERRO_CONSULTA")

    # 14. Nenhuma operação de escrita é executada.
    def test_nenhuma_escrita(self):
        self._inserir(nome="Escrita", telefone="11999990011")
        antes = self._snapshot()
        resolver_cliente_logistica(nome="Escrita", telefone="11999990011")
        resolver_cliente_logistica(nome="Nao Existe")
        depois = self._snapshot()
        self.assertEqual(antes, depois)

    # 15. Documento informado e inexistente NÃO associa por nome/telefone.
    def test_documento_inexistente_nao_associa_por_nome_telefone(self):
        self._inserir(nome="Tem Nome", telefone="11999990012",
                      cpf_cnpj_normalizado="11122233344")
        r = resolver_cliente_logistica(
            nome="Tem Nome", telefone="11999990012", cpf_cnpj="99988877766"
        )
        self.assertEqual(r["status"], "NAO_ENCONTRADO")
        self.assertIsNone(r["cliente"])
        self.assertEqual(r["candidatos"], [])

    # 16. Nome coincide com um cadastro e telefone com outro => ambos candidatos.
    def test_nome_e_telefone_em_cadastros_diferentes(self):
        self._inserir(nome="Fulano X", telefone="11999990013")
        self._inserir(nome="Beltrano Y", telefone="11999990014")
        r = resolver_cliente_logistica(nome="Fulano X", telefone="11999990014")
        self.assertEqual(r["status"], "AMBIGUO")
        ids = {c["id"] for c in r["candidatos"]}
        self.assertEqual(len(ids), 2)

    # 17. Telefone compartilhado + nome com homônimos não omite candidatos.
    def test_telefone_compartilhado_e_homonimos(self):
        self._inserir(nome="Homônimo", telefone="11999990015")
        self._inserir(nome="Homônimo", telefone="11999990015")
        self._inserir(nome="Outro", telefone="11999990015")
        r = resolver_cliente_logistica(nome="Homônimo", telefone="11999990015")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 3)

    # 18. A lista de candidatos não contém IDs duplicados.
    def test_candidatos_sem_ids_duplicados(self):
        self._inserir(nome="Dup", telefone="11999990016")
        r = resolver_cliente_logistica(nome="Dup", telefone="11999990016")
        ids = [c["id"] for c in r["candidatos"]]
        self.assertEqual(len(ids), len(set(ids)))

    # 19. Telefone com código internacional +55 e formatação.
    def test_telefone_codigo_internacional(self):
        self._inserir(nome="Internacional", telefone="+55 (11) 99999-0017")
        r = resolver_cliente_logistica(nome="Internacional", telefone="5511999990017")
        self.assertEqual(r["status"], "ENCONTRADO")

    # 20. Telefone com pontuação/caracteres adicionais de formatação.
    def test_telefone_pontuacao_adicional(self):
        self._inserir(nome="Pontuacao", telefone="11.99999/0018")
        r = resolver_cliente_logistica(nome="Pontuacao", telefone="(11) 99999-0018")
        self.assertEqual(r["status"], "ENCONTRADO")

    # 21. Nome isolado com 'João' e entrada 'JOÃO'.
    def test_nome_isolado_acentos_iguais(self):
        self._inserir(nome="JOÃO", telefone="11999990019")
        r = resolver_cliente_logistica(nome="João")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 1)

    # 22. Nome com acento diferente não produz correspondência automática.
    def test_nome_acento_diferente_sem_correspondencia(self):
        self._inserir(nome="JOÃO", telefone="11999990020")
        r = resolver_cliente_logistica(nome="Joao")
        self.assertEqual(r["status"], "NAO_ENCONTRADO")

    # 23. Telefones vazios não coincidem entre si.
    def test_telefones_vazios_nao_correspondem(self):
        self._inserir(nome="Sem Telefone", telefone="")
        r = resolver_cliente_logistica(nome="Sem Telefone", telefone="")
        # Sem telefone e sem documento, apenas nome => AMBIGUO (nunca ENCONTRADO).
        self.assertEqual(r["status"], "AMBIGUO")

    # 24. Cadastro 'João' e pesquisa 'JOÃO'.
    def test_nome_cadastro_joao_pesquisa_maiusculo(self):
        self._inserir(nome="João", telefone="11999990022")
        r = resolver_cliente_logistica(nome="JOÃO")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 1)

    # 25. Cadastro 'João' e pesquisa 'joão'.
    def test_nome_cadastro_joao_pesquisa_minusculo(self):
        self._inserir(nome="João", telefone="11999990023")
        r = resolver_cliente_logistica(nome="joão")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 1)

    # 26. Cadastro 'JOÃO' e pesquisa 'Joao' (acento diferente) => sem match.
    def test_nome_acento_diferente_joao_sem_match(self):
        self._inserir(nome="JOÃO", telefone="11999990024")
        r = resolver_cliente_logistica(nome="Joao")
        self.assertEqual(r["status"], "NAO_ENCONTRADO")

    # 27. Nome com '%' literal não é curinga.
    def test_nome_com_percentual_literal(self):
        self._inserir(nome="100% Algodão", telefone="11999990025")
        r = resolver_cliente_logistica(nome="100% Algodão")
        self.assertEqual(r["status"], "AMBIGUO")
        self.assertEqual(len(r["candidatos"]), 1)

    # 28. Nome com '_' literal não é curinga.
    def test_nome_com_underscore_literal(self):
        self._inserir(nome="A_B", telefone="11999990026")
        r = resolver_cliente_logistica(nome="AXB")
        self.assertEqual(r["status"], "NAO_ENCONTRADO")
        r2 = resolver_cliente_logistica(nome="A_B")
        self.assertEqual(r2["status"], "AMBIGUO")

    # 29. Telefone com caracteres extras: SQL e Python concordam.
    def test_telefone_caracteres_extras_sql_e_python(self):
        self._inserir(nome="Fone Extra", telefone="tel: (11) 99999-0027")
        r = resolver_cliente_logistica(nome="Fone Extra", telefone="11.99999/0027")
        self.assertEqual(r["status"], "ENCONTRADO")


if __name__ == "__main__":
    unittest.main()