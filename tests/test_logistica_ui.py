# -*- coding: utf-8 -*-
"""Testes da camada de exibição da janela FRS Logística (Etapa 5B).

Cobre as funções puras de formatação (sem Tk) usadas por ``FrmLogistica``:
campos de resumo, itens, envios, JSON inválido, campos ausentes e listas vazias.
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.ui import (
    FrmLogistica,
    aplicar_atualizacao_cliente,
    carregar_cliente_completo,
    dados_pos_salvamento,
    identificar_cliente_da_os,
    montar_dados_cliente,
    montar_dados_exibicao,
    pode_cadastrar_novo,
    pre_cadastro_novo,
    sequencia_preenchimento,
    situacao_cadastral_cliente,
)


def _resultado(os_dados, itens=None, envios=None, endereco=""):
    return {
        "os": os_dados,
        "cliente_endereco": endereco,
        "itens": itens if itens is not None else [],
        "envios": envios if envios is not None else [],
    }


class TestMontarDadosExibicao(unittest.TestCase):
    def test_os_inexistente_retorna_none(self):
        self.assertIsNone(montar_dados_exibicao(None))

    def test_resultado_sem_os_retorna_none(self):
        self.assertIsNone(montar_dados_exibicao({"os": None}))
        self.assertIsNone(montar_dados_exibicao({}))

    def test_resumo_completo(self):
        dados = montar_dados_exibicao(
            _resultado(
                {
                    "id": 10,
                    "cliente": "Cliente A",
                    "telefone_cliente_whatsapp": "1199999",
                    "equipamento": "Motor",
                    "defeito": "Falha",
                    "status": "APROVADO",
                    "status_entrega": "PENDENTE",
                    "data": "01/01/2026",
                    "data_finalizacao": "Vazio",
                    "data_entrega": "",
                },
                endereco="Rua X, 1",
            )
        )
        resumo = dados["resumo"]
        self.assertEqual(resumo["numero"], "10")
        self.assertEqual(resumo["cliente"], "Cliente A")
        self.assertEqual(resumo["telefone"], "1199999")
        self.assertEqual(resumo["equipamento"], "Motor")
        self.assertEqual(resumo["defeito"], "Falha")
        self.assertEqual(resumo["status"], "APROVADO")
        self.assertEqual(resumo["status_entrega"], "PENDENTE")
        self.assertEqual(resumo["data"], "01/01/2026")
        self.assertEqual(resumo["data_finalizacao"], "—")
        self.assertEqual(resumo["data_entrega"], "—")
        self.assertEqual(resumo["endereco"], "Rua X, 1")

    def test_campos_ausentes_viram_travessao(self):
        dados = montar_dados_exibicao(_resultado({"id": 5}))
        resumo = dados["resumo"]
        self.assertEqual(resumo["numero"], "5")
        for chave in ("cliente", "telefone", "equipamento", "defeito",
                      "status", "status_entrega", "data",
                      "data_finalizacao", "data_entrega", "endereco"):
            self.assertEqual(resumo[chave], "—", msg=chave)

    def test_defeito_usa_resumo_quando_defeito_vazio(self):
        dados = montar_dados_exibicao(
            _resultado({"id": 1, "defeito": "", "resumo_equipamento_defeito": "Motor - Falha"})
        )
        self.assertEqual(dados["resumo"]["defeito"], "Motor - Falha")

    def test_itens_lista_vazia(self):
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens=[]))
        self.assertEqual(dados["itens"], [])

    def test_itens_formatados(self):
        itens = [
            ["Produto", "1", "10.0", "10.0", "ATIVO"],
            ["Servico", "2", "5.0", "10.0", "AGUARDANDO"],
        ]
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens=itens))
        self.assertEqual(
            dados["itens"],
            [
                "Descrição: Produto | Qtd: 1 | Unit: 10.0 | Total: 10.0 | Status: ATIVO",
                "Descrição: Servico | Qtd: 2 | Unit: 5.0 | Total: 10.0 | Status: AGUARDANDO",
            ],
        )

    def test_item_cinco_campos_nao_perde_ultimo(self):
        item = ["TESTE", "1", "350.00", "350.00", "AGUARDANDO"]
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens=[item]))
        self.assertIn("AGUARDANDO", dados["itens"][0])
        self.assertIn("Status: AGUARDANDO", dados["itens"][0])

    def test_item_com_mais_de_cinco_campos(self):
        item = ["A", "1", "2.0", "2.0", "ATIVO", "extra"]
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens=[item]))
        self.assertIn("Campo 6: extra", dados["itens"][0])

    def test_item_dicionario(self):
        item = {
            "produto_id": 0,
            "nome_produto": "Carretilha",
            "quantidade": 1,
            "preco_unitario": 100.0,
            "total_item": 100.0,
        }
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens=[item]))
        linha = dados["itens"][0]
        self.assertIn("Descrição: Carretilha", linha)
        self.assertIn("Qtd: 1", linha)
        self.assertIn("Unit: 100.0", linha)
        self.assertIn("Total: 100.0", linha)

    def test_item_dicionario_vazio(self):
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens=[{}]))
        self.assertEqual(dados["itens"], [])

    def test_itens_ignora_vazios_e_malformados(self):
        itens = [[], ["", "", "", ""], "texto", ["A", "B"]]
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens=itens))
        self.assertEqual(dados["itens"], ["texto", "A | B"])

    def test_itens_tipo_invalido(self):
        dados = montar_dados_exibicao(_resultado({"id": 1}, itens="nao lista"))
        self.assertEqual(dados["itens"], [])

    def test_envios_lista_vazia(self):
        dados = montar_dados_exibicao(_resultado({"id": 1}, envios=[]))
        self.assertEqual(dados["envios"], [])

    def test_envios_formatados(self):
        envios = [
            {
                "provider": "superfrete",
                "transportadora": "Correios",
                "servico": "SEDEX",
                "status_envio": "POSTADO",
                "valor_frete": 25.5,
                "codigo_rastreio": "AB123",
            },
            {"provider": "melhor_envio", "status_envio": "RASCUNHO", "codigo_rastreio": ""},
        ]
        dados = montar_dados_exibicao(_resultado({"id": 1}, envios=envios))
        self.assertEqual(len(dados["envios"]), 2)
        linha0 = dados["envios"][0]
        self.assertIn("Provedor: superfrete", linha0)
        self.assertIn("Transportadora: Correios", linha0)
        self.assertIn("Modalidade: SEDEX", linha0)
        self.assertIn("Status: POSTADO", linha0)
        self.assertIn("Frete: R$ 25.50", linha0)
        self.assertIn("Rastreio: AB123", linha0)
        self.assertNotIn("Rastreio:", dados["envios"][1])
        self.assertNotIn("Frete:", dados["envios"][1])

    def test_envios_campo_frete_zero_nao_aparece(self):
        envios = [{"provider": "superfrete", "valor_frete": 0.0}]
        dados = montar_dados_exibicao(_resultado({"id": 1}, envios=envios))
        self.assertNotIn("Frete:", dados["envios"][0])

    def test_envios_campos_ausentes_sem_excecao(self):
        dados = montar_dados_exibicao(_resultado({"id": 1}, envios=[{}]))
        self.assertEqual(dados["envios"], [])

    def test_envios_ignora_malformados(self):
        dados = montar_dados_exibicao(_resultado({"id": 1}, envios=["x", None, {"provider": "p"}]))
        self.assertEqual(len(dados["envios"]), 1)

    def test_nao_interrompe_com_dados_minimos(self):
        dados = montar_dados_exibicao(_resultado({}))
        self.assertIsNotNone(dados)
        self.assertEqual(dados["itens"], [])
        self.assertEqual(dados["envios"], [])


class TestSituacaoCadastralCliente(unittest.TestCase):
    def test_apenas_nome_e_telefone(self):
        r = situacao_cadastral_cliente({"nome": "Ana", "telefone": "1199"})
        self.assertTrue(r["nome_preenchido"])
        self.assertTrue(r["telefone_preenchido"])
        self.assertFalse(r["completo"])
        self.assertEqual(set(r["preenchidos"]), {"nome", "telefone"})
        self.assertIn("E-mail", r["complementar"])
        self.assertNotIn("Nome", r["complementar"])

    def test_cadastro_completo(self):
        cliente = {
            "nome": "Ana", "telefone": "1199", "email": "a@a.com",
            "cpf_cnpj": "123", "cep": "1", "rua": "R", "numero": "1",
            "bairro": "B", "cidade": "C", "estado": "SP",
        }
        r = situacao_cadastral_cliente(cliente)
        self.assertTrue(r["completo"])
        self.assertEqual(r["ausentes"], [])
        self.assertEqual(r["complementar"], [])

    def test_campos_faltantes(self):
        r = situacao_cadastral_cliente({"nome": "Ana", "telefone": "1199", "cidade": "C"})
        self.assertFalse(r["completo"])
        self.assertEqual(set(r["ausentes"]), {"email", "cpf_cnpj", "cep", "rua", "numero", "bairro", "estado"})

    def test_valores_none_vazios_e_espacos(self):
        r = situacao_cadastral_cliente(
            {"nome": None, "telefone": "", "email": "   ", "cidade": "C"}
        )
        self.assertFalse(r["nome_preenchido"])
        self.assertFalse(r["telefone_preenchido"])
        self.assertIn("email", r["ausentes"])
        self.assertIn("cidade", r["preenchidos"])

    def test_cpf_nao_exposto(self):
        r = situacao_cadastral_cliente({"nome": "A", "telefone": "1", "cpf_cnpj": "12345678909"})
        # Nenhum valor sensível é retornado, apenas chaves/rótulos.
        self.assertNotIn("12345678909", str(r))
        self.assertIn("cpf_cnpj", r["preenchidos"])

    def test_nao_modifica_original(self):
        cliente = {"nome": "Ana"}
        copia = dict(cliente)
        situacao_cadastral_cliente(cliente)
        self.assertEqual(cliente, copia)

    def test_entrada_invalida(self):
        for invalida in (None, [], "texto", 123):
            r = situacao_cadastral_cliente(invalida)
            self.assertFalse(r["completo"])
            self.assertEqual(len(r["ausentes"]), 10)


class TestEdicaoClienteLogistica(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._conns = []
        self.patcher = patch("core.logistica.ui.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.db_path)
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
        for c in self._conns:
            try:
                c.close()
            except Exception:
                pass
        os.remove(self.db_path)

    def _inserir(self, **campos):
        base = {k: None for k in (
            "nome", "telefone", "email", "cpf_cnpj", "cpf_cnpj_normalizado",
            "cep", "rua", "numero", "bairro", "cidade", "estado",
        )}
        base.update(campos)
        cols = list(base.keys())
        ph = ", ".join(["?"] * len(cols))
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                f"INSERT INTO clientes ({', '.join(cols)}) VALUES ({ph})",
                tuple(base[c] for c in cols),
            )
            conn.commit()
            return cur.lastrowid

    def _count(self):
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM clientes")
            return cur.fetchone()[0]

    def test_carrega_todos_os_campos(self):
        cid = self._inserir(
            nome="Ana", telefone="1199", email="a@a.com", cpf_cnpj="123",
            cep="1", rua="R", numero="2", bairro="B", cidade="C", estado="SP",
        )
        dados = carregar_cliente_completo(cid)
        self.assertEqual(dados["id"], cid)
        self.assertEqual(dados["telefone"], "1199")
        self.assertEqual(dados["email"], "a@a.com")
        self.assertEqual(dados["bairro"], "B")

    def test_id_correto(self):
        cid = self._inserir(nome="Correto", telefone="1")
        self.assertEqual(carregar_cliente_completo(cid)["nome"], "Correto")

    def test_cliente_inexistente(self):
        self.assertIsNone(carregar_cliente_completo(999))

    def test_id_invalido(self):
        self.assertIsNone(carregar_cliente_completo(0))
        self.assertIsNone(carregar_cliente_completo("x"))
        self.assertIsNone(carregar_cliente_completo(None))

    def test_preserva_dados(self):
        cid = self._inserir(nome="Preserva", telefone="1", cidade="C")
        before = self._count()
        carregar_cliente_completo(cid)
        aplicar_atualizacao_cliente(cid)
        self.assertEqual(self._count(), before)

    def test_montar_dados_incompleto(self):
        cid = self._inserir(nome="Ana", telefone="1199")
        dados = montar_dados_cliente(carregar_cliente_completo(cid))
        self.assertFalse(dados["completo"])
        self.assertIn("E-mail", dados["complementar"])
        self.assertFalse(dados["cpf_cnpj_preenchido"])
        self.assertNotIn("123", str(dados))

    def test_atualizacao_apos_salvamento_confirmado(self):
        cid = self._inserir(nome="Ana", telefone="1199")
        resultado = aplicar_atualizacao_cliente(cid)
        self.assertTrue(resultado["ok"])
        self.assertEqual(resultado["dados"]["nome"], "Ana")

    def test_falha_na_consulta(self):
        cid = self._inserir(nome="Ana", telefone="1")
        resultado = aplicar_atualizacao_cliente(cid, carregador=lambda _id: None)
        self.assertFalse(resultado["ok"])
        self.assertIsNone(resultado["dados"])

    def test_falha_de_conexao(self):
        self.mock_get_db.side_effect = sqlite3.OperationalError("falha")
        self.assertIsNone(carregar_cliente_completo(1))

    def test_nenhum_cliente_duplicado(self):
        cid = self._inserir(nome="Ana", telefone="1199")
        before = self._count()
        carregar_cliente_completo(cid)
        aplicar_atualizacao_cliente(cid)
        self.assertEqual(self._count(), before)


class TestCadastroNovoCliente(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._conns = []
        self.patcher = patch("core.logistica.ui.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.db_path)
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
        for c in self._conns:
            try:
                c.close()
            except Exception:
                pass
        os.remove(self.db_path)

    def _count(self):
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM clientes")
            return cur.fetchone()[0]

    def test_pode_cadastrar_somente_nao_encontrado(self):
        self.assertTrue(pode_cadastrar_novo("NAO_ENCONTRADO"))
        for status in ("ENCONTRADO", "AMBIGUO", "DADOS_INSUFICIENTES", "ERRO_CONSULTA"):
            self.assertFalse(pode_cadastrar_novo(status), msg=status)

    def test_sequencia_preenchimento(self):
        seq = sequencia_preenchimento("Ana", "1199")
        self.assertEqual(seq, [None, "Ana", "1199", "", "", "", "", "", "", "", ""])

    def test_pre_cadastro_bloqueia_nome_ou_telefone_ausente(self):
        r = pre_cadastro_novo("", "1199", resolver=lambda *a, **k: {"status": "NAO_ENCONTRADO"})
        self.assertFalse(r["ok"])
        r2 = pre_cadastro_novo("Ana", "", resolver=lambda *a, **k: {"status": "NAO_ENCONTRADO"})
        self.assertFalse(r2["ok"])

    def test_pre_cadastro_bloqueia_encontrado(self):
        r = pre_cadastro_novo(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "ENCONTRADO", "cliente": {"id": 1}},
        )
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "ENCONTRADO")

    def test_pre_cadastro_bloqueia_ambiguo(self):
        r = pre_cadastro_novo(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "AMBIGUO", "candidatos": [{"id": 1}]},
        )
        self.assertFalse(r["ok"])

    def test_pre_cadastro_bloqueia_erro(self):
        r = pre_cadastro_novo(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "ERRO_CONSULTA"},
        )
        self.assertFalse(r["ok"])

    def test_pre_cadastro_libera_nao_encontrado(self):
        r = pre_cadastro_novo(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "NAO_ENCONTRADO"},
        )
        self.assertTrue(r["ok"])

    def test_pre_cadastro_nao_grava(self):
        before = self._count()
        pre_cadastro_novo(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "NAO_ENCONTRADO"},
        )
        self.assertEqual(self._count(), before)

    def test_pos_salvamento_identificado(self):
        r = dados_pos_salvamento(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "ENCONTRADO", "cliente": {"id": 7}},
        )
        self.assertTrue(r["identificado"])
        self.assertEqual(r["cliente_id"], 7)

    def test_pos_salvamento_ambiguo_nao_vincula(self):
        r = dados_pos_salvamento(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "AMBIGUO", "candidatos": [{"id": 1}]},
        )
        self.assertFalse(r["identificado"])
        self.assertIsNone(r["cliente_id"])

    def test_pos_salvamento_erro_nao_vincula(self):
        r = dados_pos_salvamento(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "ERRO_CONSULTA"},
        )
        self.assertFalse(r["identificado"])

    def test_nenhuma_duplicidade_nos_testes(self):
        before = self._count()
        pre_cadastro_novo("Ana", "1199", resolver=lambda *a, **k: {"status": "NAO_ENCONTRADO"})
        dados_pos_salvamento("Ana", "1199", resolver=lambda *a, **k: {"status": "NAO_ENCONTRADO"})
        self.assertEqual(self._count(), before)


class TestIntegracaoClienteOs(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._conns = []
        self.patcher = patch("core.logistica.ui.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.db_path)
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
        for c in self._conns:
            try:
                c.close()
            except Exception:
                pass
        os.remove(self.db_path)

    def _inserir(self, **campos):
        base = {k: None for k in (
            "nome", "telefone", "email", "cpf_cnpj", "cpf_cnpj_normalizado",
            "cep", "rua", "numero", "bairro", "cidade", "estado",
        )}
        base.update(campos)
        cols = list(base.keys())
        ph = ", ".join(["?"] * len(cols))
        with self.mock_get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                f"INSERT INTO clientes ({', '.join(cols)}) VALUES ({ph})",
                tuple(base[c] for c in cols),
            )
            conn.commit()
            return cur.lastrowid

    def _os(self, nome="Ana", telefone="1199"):
        return {"cliente": nome, "telefone_cliente_whatsapp": telefone}

    def test_encontrado_carrega_pelo_id(self):
        cid = self._inserir(nome="Ana", telefone="1199", bairro="B")
        resolver = Mock(return_value={"status": "ENCONTRADO", "cliente": {"id": cid}})
        info = identificar_cliente_da_os(self._os(), resolver=resolver)
        resolver.assert_called_once_with("Ana", "1199")
        self.assertEqual(info["status"], "ENCONTRADO")
        self.assertEqual(info["cliente_id"], cid)
        self.assertEqual(info["dados"]["bairro"], "B")

    def test_nao_encontrado(self):
        info = identificar_cliente_da_os(
            self._os(), resolver=lambda *a, **k: {"status": "NAO_ENCONTRADO"}
        )
        self.assertEqual(info["status"], "NAO_ENCONTRADO")
        self.assertIsNone(info["dados"])

    def test_ambiguo(self):
        info = identificar_cliente_da_os(
            self._os(), resolver=lambda *a, **k: {"status": "AMBIGUO", "candidatos": [{"id": 1}]}
        )
        self.assertEqual(info["status"], "AMBIGUO")
        self.assertIsNone(info["cliente_id"])

    def test_dados_insuficientes(self):
        info = identificar_cliente_da_os(
            self._os(), resolver=lambda *a, **k: {"status": "DADOS_INSUFICIENTES"}
        )
        self.assertEqual(info["status"], "DADOS_INSUFICIENTES")

    def test_erro_consulta(self):
        info = identificar_cliente_da_os(
            self._os(), resolver=lambda *a, **k: {"status": "ERRO_CONSULTA"}
        )
        self.assertEqual(info["status"], "ERRO_CONSULTA")

    def test_encontrado_id_invalido_vira_erro(self):
        for ruim in (None, 0, -1, "x"):
            info = identificar_cliente_da_os(
                self._os(),
                resolver=lambda *a, **k: {"status": "ENCONTRADO", "cliente": {"id": ruim}},
            )
            self.assertEqual(info["status"], "ERRO_CONSULTA", msg=repr(ruim))
            self.assertIsNone(info["cliente_id"])

    def test_encontrado_sem_dados_vira_erro(self):
        info = identificar_cliente_da_os(
            self._os(),
            resolver=lambda *a, **k: {"status": "ENCONTRADO", "cliente": {"id": 5}},
            carregador=lambda _id: None,
        )
        self.assertEqual(info["status"], "ERRO_CONSULTA")
        self.assertIsNone(info["dados"])

    def test_pos_salvamento_id_invalido(self):
        for ruim in (None, 0, -1, "x"):
            r = dados_pos_salvamento(
                "Ana", "1199",
                resolver=lambda *a, **k: {"status": "ENCONTRADO", "cliente": {"id": ruim}},
            )
            self.assertFalse(r["identificado"], msg=repr(ruim))
            self.assertIsNone(r["cliente_id"])

    def test_pos_salvamento_id_valido(self):
        r = dados_pos_salvamento(
            "Ana", "1199",
            resolver=lambda *a, **k: {"status": "ENCONTRADO", "cliente": {"id": 9}},
        )
        self.assertTrue(r["identificado"])
        self.assertEqual(r["cliente_id"], 9)


class TestFluxoConsultaCliente(unittest.TestCase):
    """Testa _integrar_cliente e _definir_contexto_cliente sem abrir Tk."""

    def _instancia(self):
        inst = object.__new__(FrmLogistica)
        inst._cliente_logistica_id = None
        inst._cliente_nome = ""
        inst._cliente_telefone = ""
        inst._status_resolver_original = None
        inst._atualizar_secao_cliente = Mock()
        inst._definir_contexto_cliente = Mock()
        inst._definir_mensagem = Mock()
        inst._renderizar_acao_cadastro_novo = Mock()
        inst._limpar_secao_cliente = Mock()
        return inst

    def test_encontrado_carrega_pelo_id(self):
        inst = self._instancia()
        info = {
            "status": "ENCONTRADO", "cliente_id": 3, "dados": {"id": 3, "nome": "Ana"},
            "nome": "Ana", "telefone": "1199", "motivo": "",
        }
        with patch("core.logistica.ui.identificar_cliente_da_os", return_value=info):
            inst._integrar_cliente({"os": {"cliente": "Ana", "telefone_cliente_whatsapp": "1199"}})
        self.assertEqual(inst._cliente_logistica_id, 3)
        inst._atualizar_secao_cliente.assert_called_once()

    def test_nao_encontrado_habilita_cadastro(self):
        inst = self._instancia()
        info = {"status": "NAO_ENCONTRADO", "cliente_id": None, "dados": None,
                "nome": "Ana", "telefone": "1199", "motivo": ""}
        with patch("core.logistica.ui.identificar_cliente_da_os", return_value=info):
            inst._integrar_cliente({"os": {"cliente": "Ana", "telefone_cliente_whatsapp": "1199"}})
        inst._definir_contexto_cliente.assert_called_once_with("Ana", "1199", "NAO_ENCONTRADO")
        self.assertIsNone(inst._cliente_logistica_id)
        inst._atualizar_secao_cliente.assert_not_called()

    def test_ambiguo_nao_habilita(self):
        inst = self._instancia()
        info = {"status": "AMBIGUO", "cliente_id": None, "dados": None,
                "nome": "Ana", "telefone": "1199", "motivo": ""}
        with patch("core.logistica.ui.identificar_cliente_da_os", return_value=info):
            inst._integrar_cliente({"os": {"cliente": "Ana", "telefone_cliente_whatsapp": "1199"}})
        inst._definir_contexto_cliente.assert_called_once_with("Ana", "1199", "AMBIGUO")

    def test_dados_insuficientes_nao_habilita(self):
        inst = self._instancia()
        info = {"status": "DADOS_INSUFICIENTES", "cliente_id": None, "dados": None,
                "nome": "Ana", "telefone": "1199", "motivo": ""}
        with patch("core.logistica.ui.identificar_cliente_da_os", return_value=info):
            inst._integrar_cliente({"os": {"cliente": "Ana", "telefone_cliente_whatsapp": "1199"}})
        inst._definir_contexto_cliente.assert_called_once_with("Ana", "1199", "DADOS_INSUFICIENTES")

    def test_erro_consulta_nao_habilita(self):
        inst = self._instancia()
        info = {"status": "ERRO_CONSULTA", "cliente_id": None, "dados": None,
                "nome": "Ana", "telefone": "1199", "motivo": ""}
        with patch("core.logistica.ui.identificar_cliente_da_os", return_value=info):
            inst._integrar_cliente({"os": {"cliente": "Ana", "telefone_cliente_whatsapp": "1199"}})
        inst._definir_contexto_cliente.assert_called_once_with("Ana", "1199", "ERRO_CONSULTA")

    def test_botao_obsoleto_desaparece(self):
        inst = object.__new__(FrmLogistica)
        inst._cliente_nome = ""
        inst._cliente_telefone = ""
        inst._status_resolver_original = None
        inst._renderizar_acao_cadastro_novo = Mock()
        inst._limpar_secao_cliente = Mock()

        FrmLogistica._definir_contexto_cliente(inst, "Ana", "1199", "NAO_ENCONTRADO")
        inst._renderizar_acao_cadastro_novo.assert_called_once()

        FrmLogistica._definir_contexto_cliente(inst, "Ana", "1199", "ERRO_CONSULTA")
        inst._limpar_secao_cliente.assert_called_once()
        # Não renderiza novamente a ação de cadastro.
        inst._renderizar_acao_cadastro_novo.assert_called_once()


if __name__ == "__main__":
    unittest.main()