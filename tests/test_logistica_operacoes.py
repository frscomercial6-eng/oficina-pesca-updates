# -*- coding: utf-8 -*-
"""Testes da Etapa 1 de Logística: operações persistentes e migração."""

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import config

config.CAMINHO_LOG = os.path.join(tempfile.mkdtemp(prefix="log_operacoes_test_"), "teste.log")

from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.repository import (
    atualizar_operacao_logistica,
    atualizar_origem_envio,
    avancar_operacao_logistica,
    criar_envio,
    criar_operacao_logistica,
    listar_operacoes_logisticas,
    listar_envios,
    obter_operacao_logistica,
    vincular_operacao_a_venda,
)
from core.logistica.service import (
    OPERACAO_CARTA_CRIADA,
    OPERACAO_CARTA_DESCONHECIDA,
    OPERACAO_COTADO,
    OPERACAO_ENTREGA_PROPRIA,
    OPERACAO_ETIQUETA_GERADA,
    OPERACAO_FALHA,
    OPERACAO_PAGO,
    OPERACAO_PENDENTE_CONCILIACAO,
    OPERACAO_RASCUNHO,
    OPERACAO_VINCULADO,
    transicao_operacao_permitida,
)


class TestOperacoesLogistica(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self._conns = []
        self.patcher = patch("config.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            self._conns.append(conn)
            return conn

        self.mock_get_db.side_effect = _get_conn

    def tearDown(self):
        self.patcher.stop()
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        os.remove(self.temp_db_path)

    def _conn(self):
        return self.mock_get_db()

    def _criar_operacao_etiqueta(
        self, operation_id: str, conn=None, **dados
    ):
        criar_operacao_logistica(
            {"operation_id": operation_id, "provider": "superfrete", **dados},
            conn=conn,
        )
        avancar_operacao_logistica(operation_id, OPERACAO_COTADO, conn=conn)
        avancar_operacao_logistica(operation_id, "CARTA_INICIADA", conn=conn)
        avancar_operacao_logistica(operation_id, OPERACAO_CARTA_CRIADA, conn=conn)
        avancar_operacao_logistica(operation_id, "CHECKOUT_INICIADO", conn=conn)
        avancar_operacao_logistica(operation_id, OPERACAO_PAGO, conn=conn)
        avancar_operacao_logistica(
            operation_id, OPERACAO_ETIQUETA_GERADA, conn=conn
        )

    def test_migracao_banco_novo(self):
        garantir_estrutura_logistica()
        conn = self._conn()
        nomes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        conn.close()
        self.assertIn("operacoes_logisticas", nomes)
        self.assertIn("envios", nomes)

    def test_migracao_banco_legado_preserva_dados(self):
        conn = self._conn()
        conn.execute(
            """
            CREATE TABLE envios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                os_id INTEGER,
                provider TEXT NOT NULL DEFAULT '',
                provider_shipment_id TEXT,
                transportadora TEXT,
                servico TEXT,
                codigo_rastreio TEXT,
                tracking_url TEXT,
                valor_frete REAL DEFAULT 0,
                peso REAL DEFAULT 0,
                dims_json TEXT,
                status_envio TEXT,
                data_envio TEXT,
                previsao_entrega TEXT,
                payload_json TEXT,
                criado_em TEXT,
                atualizado_em TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO envios (os_id, provider, status_envio) "
            "VALUES (?, ?, ?)",
            (99, "superfrete", "RASCUNHO"),
        )
        conn.commit()
        conn.close()

        garantir_estrutura_logistica()
        garantir_estrutura_logistica()

        conn = self._conn()
        row = conn.execute(
            "SELECT os_id, provider, status_envio FROM envios WHERE os_id = 99"
        ).fetchone()
        colunas = {
            row[1] for row in conn.execute("PRAGMA table_info(envios)").fetchall()
        }
        conn.close()
        self.assertEqual(row, (99, "superfrete", "RASCUNHO"))
        self.assertIn("source_type", colunas)
        self.assertIn("source_id", colunas)

    def test_operation_id_unico(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica({"operation_id": "op-1", "provider": "superfrete"})
        with self.assertRaises(sqlite3.IntegrityError):
            criar_operacao_logistica(
                {"operation_id": "op-1", "provider": "melhor_envio"}
            )

    def test_estados_e_transicoes(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {"operation_id": "op-2", "provider": "superfrete"}
        )
        avancar_operacao_logistica("op-2", OPERACAO_COTADO)
        self.assertEqual(
            obter_operacao_logistica("op-2")["state"], OPERACAO_COTADO
        )
        with self.assertRaises(ValueError):
            avancar_operacao_logistica("op-2", OPERACAO_VINCULADO)
        with self.assertRaises(ValueError):
            avancar_operacao_logistica("op-2", OPERACAO_COTADO)

    def test_entrega_propria_pode_vincular(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {
                "operation_id": "op-entrega-propria",
                "provider": "entrega_propria",
                "state": OPERACAO_ENTREGA_PROPRIA,
            }
        )
        atualizar_operacao_logistica(
            "op-entrega-propria", {"source_type": "PDV", "source_id": 77}
        )
        avancar_operacao_logistica("op-entrega-propria", OPERACAO_VINCULADO)
        operacao = obter_operacao_logistica("op-entrega-propria")
        self.assertEqual(operacao["state"], OPERACAO_VINCULADO)
        self.assertEqual(operacao["source_type"], "PDV")
        self.assertEqual(operacao["source_id"], 77)

    def test_transicoes_conciliacao(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {"operation_id": "op-3", "provider": "superfrete"}
        )
        avancar_operacao_logistica("op-3", OPERACAO_COTADO)
        avancar_operacao_logistica("op-3", "CARTA_INICIADA")
        avancar_operacao_logistica("op-3", OPERACAO_CARTA_DESCONHECIDA)
        avancar_operacao_logistica("op-3", OPERACAO_PENDENTE_CONCILIACAO)
        avancar_operacao_logistica("op-3", OPERACAO_CARTA_CRIADA)
        avancar_operacao_logistica("op-3", "CHECKOUT_INICIADO")
        avancar_operacao_logistica("op-3", "CHECKOUT_DESCONHECIDO")
        avancar_operacao_logistica("op-3", OPERACAO_PAGO)
        avancar_operacao_logistica("op-3", OPERACAO_ETIQUETA_GERADA)
        atualizar_operacao_logistica(
            "op-3", {"source_type": "PDV", "source_id": 33}
        )
        avancar_operacao_logistica("op-3", OPERACAO_VINCULADO)
        self.assertEqual(
            obter_operacao_logistica("op-3")["state"], OPERACAO_VINCULADO
        )

    def test_transicao_invalida_nao_regrediu(self):
        ok, _ = transicao_operacao_permitida(OPERACAO_FALHA, OPERACAO_RASCUNHO)
        self.assertFalse(ok)
        ok, _ = transicao_operacao_permitida(OPERACAO_PAGO, OPERACAO_COTADO)
        self.assertFalse(ok)

    def test_multiplos_envios_por_origem(self):
        garantir_estrutura_logistica()
        criar_envio({"source_type": "PDV", "source_id": 10, "provider": "superfrete"})
        criar_envio({"source_type": "PDV", "source_id": 10, "provider": "melhor_envio"})
        self.assertEqual(len(listar_envios(source_type="PDV", source_id=10)), 2)

    def test_payload_hash_deterministico(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {
                "operation_id": "op-4",
                "provider": "superfrete",
                "payload_json": {"b": 2, "a": 1},
            }
        )
        primeiro = obter_operacao_logistica("op-4")
        atualizar_operacao_logistica(
            "op-4", {"payload_json": {"a": 1, "b": 2}}
        )
        segundo = obter_operacao_logistica("op-4")
        self.assertEqual(primeiro["payload_hash"], segundo["payload_hash"])

    def test_listar_filtros(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {"operation_id": "op-5", "provider": "superfrete", "state": OPERACAO_COTADO}
        )
        criar_operacao_logistica(
            {"operation_id": "op-6", "provider": "melhor_envio"}
        )
        self.assertEqual(len(listar_operacoes_logisticas(provider="superfrete")), 1)
        self.assertEqual(
            len(listar_operacoes_logisticas(state=OPERACAO_COTADO)), 1
        )

    def test_transacao_externa_rollback(self):
        garantir_estrutura_logistica()
        conn = self._conn()
        conn.execute("BEGIN")
        criar_operacao_logistica(
            {"operation_id": "op-7", "provider": "superfrete"}, conn=conn
        )
        avancar_operacao_logistica("op-7", OPERACAO_COTADO, conn=conn)
        conn.rollback()
        self.assertIsNone(obter_operacao_logistica("op-7", conn=conn))
        conn.close()

    def test_atomicidade_venda_e_vinculo(self):
        garantir_estrutura_logistica()
        conn = self._conn()
        conn.execute(
            "CREATE TABLE pdv_vendas (id INTEGER PRIMARY KEY AUTOINCREMENT, total REAL)"
        )
        conn.commit()
        criar_operacao_logistica(
            {"operation_id": "op-8", "provider": "superfrete"}, conn=conn
        )
        avancar_operacao_logistica("op-8", OPERACAO_COTADO, conn=conn)
        avancar_operacao_logistica("op-8", "CARTA_INICIADA", conn=conn)
        avancar_operacao_logistica("op-8", OPERACAO_CARTA_CRIADA, conn=conn)
        avancar_operacao_logistica("op-8", "CHECKOUT_INICIADO", conn=conn)
        avancar_operacao_logistica("op-8", OPERACAO_PAGO, conn=conn)
        avancar_operacao_logistica("op-8", OPERACAO_ETIQUETA_GERADA, conn=conn)

        cur = conn.execute("INSERT INTO pdv_vendas (total) VALUES (?)", (50.0,))
        venda_id = int(cur.lastrowid)
        vincular_operacao_a_venda("op-8", venda_id, conn=conn)
        conn.commit()

        operacao = obter_operacao_logistica("op-8", conn=conn)
        venda = conn.execute(
            "SELECT id FROM pdv_vendas WHERE id = ?", (venda_id,)
        ).fetchone()
        conn.close()
        self.assertEqual(operacao["source_id"], venda_id)
        self.assertEqual(operacao["state"], OPERACAO_VINCULADO)
        self.assertIsNotNone(venda)

    def test_payload_hash_manual_correto(self):
        garantir_estrutura_logistica()
        payload = {"b": 2, "a": 1}
        texto = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(texto.encode("utf-8")).hexdigest()
        criar_operacao_logistica(
            {
                "operation_id": "op-hash-ok",
                "provider": "superfrete",
                "payload_json": payload,
                "payload_hash": digest,
            }
        )
        operacao = obter_operacao_logistica("op-hash-ok")
        self.assertEqual(operacao["payload_hash"], digest)

    def test_payload_hash_manual_divergente_rejeitado(self):
        garantir_estrutura_logistica()
        with self.assertRaises(ValueError):
            criar_operacao_logistica(
                {
                    "operation_id": "op-hash-bad",
                    "provider": "superfrete",
                    "payload_json": {"a": 1},
                    "payload_hash": "0" * 64,
                }
            )
        self.assertIsNone(obter_operacao_logistica("op-hash-bad"))

    def test_payload_hash_so_com_payload_rejeitado(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {"operation_id": "op-hash-alone", "provider": "superfrete"}
        )
        with self.assertRaises(ValueError):
            atualizar_operacao_logistica(
                "op-hash-alone", {"payload_hash": "0" * 64}
            )

    def test_atualizacao_payload_recalcula_hash(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {
                "operation_id": "op-hash-update",
                "provider": "superfrete",
                "payload_json": {"a": 1},
            }
        )
        atualizar_operacao_logistica(
            "op-hash-update", {"payload_json": {"b": 2}}
        )
        operacao = obter_operacao_logistica("op-hash-update")
        texto = json.dumps({"b": 2}, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(texto.encode("utf-8")).hexdigest()
        self.assertEqual(operacao["payload_hash"], digest)

    def test_atualizacao_payload_hash_divergente_nao_persiste(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {
                "operation_id": "op-hash-update-bad",
                "provider": "superfrete",
                "payload_json": {"a": 1},
            }
        )
        anterior = obter_operacao_logistica("op-hash-update-bad")
        with self.assertRaises(ValueError):
            atualizar_operacao_logistica(
                "op-hash-update-bad",
                {"payload_json": {"b": 2}, "payload_hash": "0" * 64},
            )
        atual = obter_operacao_logistica("op-hash-update-bad")
        self.assertEqual(atual["payload_json"], anterior["payload_json"])
        self.assertEqual(atual["payload_hash"], anterior["payload_hash"])

    def test_criar_envio_com_conexao_externa_rollback(self):
        garantir_estrutura_logistica()
        conn = self._conn()
        conn.execute("BEGIN")
        criar_envio(
            {"source_type": "PDV", "source_id": 10, "provider": "superfrete"},
            conn=conn,
        )
        conn.rollback()
        self.assertEqual(listar_envios(source_type="PDV", source_id=10), [])
        conn.execute("SELECT 1")
        conn.close()

    def test_atualizar_origem_envio_com_conexao_externa_rollback(self):
        garantir_estrutura_logistica()
        envio_id = criar_envio({"provider": "superfrete"})
        conn = self._conn()
        conn.execute("BEGIN")
        atualizar_origem_envio(envio_id, "PDV", 10, conn=conn)
        conn.rollback()
        rows = listar_envios(provider="superfrete")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], envio_id)
        self.assertEqual(rows[0]["source_type"], "")
        self.assertIsNone(rows[0]["source_id"])
        conn.execute("SELECT 1")
        conn.close()

    def test_vincular_source_type_incorreto(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta("op-vin-st", source_type="OS")
        with self.assertRaises(ValueError):
            vincular_operacao_a_venda("op-vin-st", 10)
        operacao = obter_operacao_logistica("op-vin-st")
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)
        self.assertEqual(operacao["source_type"], "OS")

    def test_vincular_source_id_de_outra_venda(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta("op-vin-id", source_id=10)
        with self.assertRaises(ValueError):
            vincular_operacao_a_venda("op-vin-id", 20)
        operacao = obter_operacao_logistica("op-vin-id")
        self.assertEqual(operacao["source_id"], 10)
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)

    def test_vincular_mesma_venda_idempotente(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta("op-vin-idem")
        vincular_operacao_a_venda("op-vin-idem", 50)
        vincular_operacao_a_venda("op-vin-idem", 50)
        operacao = obter_operacao_logistica("op-vin-idem")
        self.assertEqual(operacao["source_id"], 50)
        self.assertEqual(operacao["state"], OPERACAO_VINCULADO)

    def test_vincular_segunda_venda_rejeitado(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta("op-vin-second")
        vincular_operacao_a_venda("op-vin-second", 50)
        with self.assertRaises(ValueError):
            vincular_operacao_a_venda("op-vin-second", 51)
        operacao = obter_operacao_logistica("op-vin-second")
        self.assertEqual(operacao["source_id"], 50)

    def test_alterar_origem_apos_vinculo_rejeitado(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta("op-vin-origin")
        vincular_operacao_a_venda("op-vin-origin", 60)
        with self.assertRaises(ValueError):
            atualizar_operacao_logistica(
                "op-vin-origin", {"source_id": 61}
            )
        with self.assertRaises(ValueError):
            atualizar_operacao_logistica(
                "op-vin-origin", {"source_type": "OS"}
            )
        operacao = obter_operacao_logistica("op-vin-origin")
        self.assertEqual(operacao["source_id"], 60)
        self.assertEqual(operacao["source_type"], "PDV")

    def test_avancar_vinculado_rejeita_origem_incompativel_em_extras(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta(
            "op-vin-extra", source_type="PDV", source_id=50
        )
        with self.assertRaises(ValueError):
            avancar_operacao_logistica(
                "op-vin-extra",
                OPERACAO_VINCULADO,
                source_type="OS",
            )
        operacao = obter_operacao_logistica("op-vin-extra")
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)
        self.assertEqual(operacao["source_type"], "PDV")
        self.assertEqual(operacao["source_id"], 50)

        with self.assertRaises(ValueError):
            avancar_operacao_logistica(
                "op-vin-extra",
                OPERACAO_VINCULADO,
                source_id=51,
            )
        operacao = obter_operacao_logistica("op-vin-extra")
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)
        self.assertEqual(operacao["source_id"], 50)

        self._criar_operacao_etiqueta("op-vin-extra-vazio")
        with self.assertRaises(ValueError):
            avancar_operacao_logistica(
                "op-vin-extra-vazio",
                OPERACAO_VINCULADO,
                source_type="PDV",
                source_id=50,
            )
        operacao = obter_operacao_logistica("op-vin-extra-vazio")
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)
        self.assertEqual(operacao["source_type"], "")
        self.assertIsNone(operacao["source_id"])

        self._criar_operacao_etiqueta(
            "op-vin-extra-os", source_type="OS", source_id=10
        )
        with self.assertRaises(ValueError):
            avancar_operacao_logistica(
                "op-vin-extra-os",
                OPERACAO_VINCULADO,
                source_type="PDV",
                source_id=10,
            )
        operacao = obter_operacao_logistica("op-vin-extra-os")
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)
        self.assertEqual(operacao["source_type"], "OS")
        self.assertEqual(operacao["source_id"], 10)

    def test_avancar_vinculado_persiste_source_type_canonico(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta(
            "op-vin-canon", source_type=" pdv ", source_id=50
        )
        with self.assertRaises(ValueError):
            avancar_operacao_logistica(
                "op-vin-canon",
                OPERACAO_VINCULADO,
                source_id=0,
            )
        operacao = obter_operacao_logistica("op-vin-canon")
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)

        avancar_operacao_logistica(
            "op-vin-canon",
            OPERACAO_VINCULADO,
            source_type=" pdv ",
        )
        operacao = obter_operacao_logistica("op-vin-canon")
        self.assertEqual(operacao["state"], OPERACAO_VINCULADO)
        self.assertEqual(operacao["source_type"], "PDV")
        self.assertEqual(operacao["source_id"], 50)

        self._criar_operacao_etiqueta(
            "op-vin-canon-lower", source_type="PDV", source_id=50
        )
        avancar_operacao_logistica(
            "op-vin-canon-lower",
            OPERACAO_VINCULADO,
            source_type="pdv",
        )
        operacao = obter_operacao_logistica("op-vin-canon-lower")
        self.assertEqual(operacao["state"], OPERACAO_VINCULADO)
        self.assertEqual(operacao["source_type"], "PDV")
        self.assertEqual(operacao["source_id"], 50)

    def test_vincular_rejeita_ids_invalidos(self):
        garantir_estrutura_logistica()
        self._criar_operacao_etiqueta(
            "op-vin-id-invalid", source_type="PDV", source_id=50
        )
        for venda_id in (0, -1, 1.5, "abc", "", None):
            with self.subTest(venda_id=venda_id):
                with self.assertRaises(ValueError):
                    vincular_operacao_a_venda("op-vin-id-invalid", venda_id)
        operacao = obter_operacao_logistica("op-vin-id-invalid")
        self.assertEqual(operacao["state"], OPERACAO_ETIQUETA_GERADA)
        self.assertEqual(operacao["source_id"], 50)

        vincular_operacao_a_venda("op-vin-id-invalid", "50")
        operacao = obter_operacao_logistica("op-vin-id-invalid")
        self.assertEqual(operacao["state"], OPERACAO_VINCULADO)
        self.assertEqual(operacao["source_id"], 50)

    def test_rollback_apos_tentativa_invalida_de_vinculo(self):
        garantir_estrutura_logistica()
        conn = self._conn()
        conn.execute("BEGIN")
        self._criar_operacao_etiqueta("op-vin-rollback", conn=conn, source_type="OS")
        with self.assertRaises(ValueError):
            vincular_operacao_a_venda("op-vin-rollback", 70, conn=conn)
        conn.rollback()
        self.assertIsNone(obter_operacao_logistica("op-vin-rollback", conn=conn))
        conn.close()

    def test_transicao_concorrente_estado_desatualizado(self):
        garantir_estrutura_logistica()
        criar_operacao_logistica(
            {"operation_id": "op-race", "provider": "superfrete"}
        )
        avancar_operacao_logistica("op-race", OPERACAO_COTADO)
        desatualizado = {
            "state": OPERACAO_RASCUNHO,
            "source_type": "",
            "source_id": None,
        }
        with patch(
            "core.logistica.repository.obter_operacao_logistica",
            return_value=desatualizado,
        ):
            with self.assertRaises(ValueError):
                avancar_operacao_logistica("op-race", OPERACAO_COTADO)
        self.assertEqual(
            obter_operacao_logistica("op-race")["state"], OPERACAO_COTADO
        )


if __name__ == "__main__":
    unittest.main()