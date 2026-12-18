# -*- coding: utf-8 -*-
"""Testes da integração da FRS Logística com a tela de O.S."""

from __future__ import annotations

import json
import sqlite3
import threading
from unittest.mock import Mock

import pytest

import config
import core.logistica.os_integration as integracao
from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.repository import (
    _CAMPOS_ENVIO,
    avancar_operacao_logistica,
    criar_envio,
    criar_operacao_logistica,
    listar_envios,
    listar_operacoes_logisticas,
    verificar_envio_externo_livre,
)
from core.logistica.providers.base import ErroProvedor
from core.logistica.service import (
    OPERACAO_CARTA_INICIADA,
    OPERACAO_CANCELADO,
    OPERACAO_PENDENTE_CONCILIACAO,
    OPERACAO_VINCULADO,
)


@pytest.fixture
def banco(monkeypatch, tmp_path):
    caminho = tmp_path / "oficina-logistica-os.db"

    def abrir():
        conn = sqlite3.connect(caminho)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    monkeypatch.setattr(config, "get_db_connection", abrir)
    monkeypatch.setattr(
        config,
        "obter_status_acesso_centralizado",
        lambda: {
            "licenca_ativa": True,
            "bloqueada": False,
            "tipo": "MENSAL",
        },
    )
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda _role: True)
    import core.financeiro.repository as financeiro_repository
    import core.logistica.acesso as logistica_acesso
    import core.os_repository as os_repository
    import core.os_service as os_service

    monkeypatch.setattr(os_repository, "get_db_connection", abrir)
    monkeypatch.setattr(os_service, "get_db_connection", abrir)
    monkeypatch.setattr(financeiro_repository, "get_db_connection", abrir)
    monkeypatch.setattr(
        logistica_acesso,
        "pode_acessar_logistica",
        lambda role: str(role).upper() in {"ADMIN", "OFICINA"},
    )
    with abrir() as conn:
        conn.execute(
            """
            CREATE TABLE orcamentos_aguardo (
                id INTEGER PRIMARY KEY,
                cliente TEXT,
                telefone_cliente_whatsapp TEXT,
                equipamento TEXT,
                defeito TEXT,
                resumo_equipamento_defeito TEXT,
                status TEXT,
                status_entrega TEXT,
                valor_total REAL,
                sinal REAL DEFAULT 0,
                saldo REAL DEFAULT 0,
                data TEXT,
                data_finalizacao TEXT,
                data_entrega TEXT,
                itens_detalhes TEXT,
                dados_adicionais TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE fluxo_caixa (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                data TEXT,
                descricao TEXT,
                tipo TEXT,
                valor REAL,
                categoria TEXT,
                metodo_pagamento TEXT
            )
            """
        )
        conn.execute(
            "CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)"
        )
        conn.commit()
    garantir_estrutura_logistica()
    return caminho


def inserir_os(
    caminho,
    os_id=701,
    equipamentos=None,
    endereco="Rua Teste, 10 - CEP 12345-678",
):
    equipamentos = equipamentos or [
        {
            "equipamento": "CARRETILHA",
            "defeito": "TRAVA",
            "itens": [["SERVIÇO", "1", "100.0", "100.0", "ATIVO"]],
            "opcional": 0,
            "frete": 0,
            "desconto": 0,
            "prazo": "7 dias úteis",
            "obs": "",
        }
    ]
    adicionais = {
        "cliente_endereco": endereco,
        "equipamentos": equipamentos,
    }
    with sqlite3.connect(caminho) as conn:
        conn.execute(
            """
            INSERT INTO orcamentos_aguardo (
                id, cliente, telefone_cliente_whatsapp, equipamento, defeito,
                resumo_equipamento_defeito, status, valor_total, data,
                itens_detalhes, dados_adicionais
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                os_id,
                "CLIENTE",
                "11999999999",
                equipamentos[0]["equipamento"],
                equipamentos[0]["defeito"],
                (
                    f"{equipamentos[0]['equipamento']} - "
                    f"{equipamentos[0]['defeito']}"
                ),
                "APROVADO",
                100,
                "01/12/2026",
                json.dumps(equipamentos[0]["itens"]),
                json.dumps(adicionais),
            ),
        )
        conn.commit()


def cotacao():
    return {
        "provider": "superfrete",
        "provider_quote_id": "quote-1",
        "transportadora": "Transportadora A",
        "servico": "SEDEX",
        "valor_cotado": 25.5,
        "prazo_dias": 3,
        "service_id": 1,
    }


def volumes():
    return [
        {
            "peso_kg": 0.5,
            "altura_cm": 10,
            "largura_cm": 20,
            "comprimento_cm": 30,
        }
    ]


def dados_envio():
    return {
        "volumes": volumes(),
        "remetente": {"name": "Oficina", "postal_code": "07000-000"},
        "destinatario": {"name": "Cliente", "postal_code": "12345-678"},
        "valor_segurado": 100,
    }


def resultado_externo():
    return {
        "provider": "superfrete",
        "provider_shipment_id": "pedido-123",
        "transportadora": "Transportadora A",
        "servico": "SEDEX",
        "codigo_rastreio": "BR123",
        "tracking_url": "https://rastreio/BR123",
        "valor_cotado": 25.5,
        "valor_cobrado_cliente": 30,
        "custo_real_transportadora": 25.5,
        "resultado_frete": 4.5,
        "status_envio": "CONTRATADO",
        "payload_json": {"pedido": 123},
    }


def contratar(monkeypatch, banco_path, os_id=701, ref="equip-0"):
    inserir_os(banco_path, os_id=os_id)
    contratador = Mock(return_value=resultado_externo())
    retorno = integracao.contratar_frete_os(
        os_id,
        "ADMIN",
        ref,
        cotacao(),
        dados_envio(),
        30,
        contratador=contratador,
    )
    return retorno, contratador


def test_bloqueia_entrada_sem_os_definitiva(banco):
    with pytest.raises(integracao.ErroLogisticaOS, match="ainda não possui"):
        integracao.obter_estado_logistica_os(9999, "ADMIN")


def test_controle_de_acesso_e_fail_closed(monkeypatch, banco):
    inserir_os(banco)
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda _role: False)
    with pytest.raises(PermissionError):
        integracao.cotar_fretes_os(
            701,
            "VENDEDOR",
            "equip-0",
            {
                "origem_cep": "07000-000",
                "destino_cep": "12345-678",
                "volumes": volumes(),
            },
        )


def test_cotacao_valida_os_e_equipamento(monkeypatch, banco):
    inserir_os(banco)
    cotar = Mock(return_value=[cotacao()])
    monkeypatch.setattr(integracao, "cotar_fretes", cotar)
    retorno = integracao.cotar_fretes_os(
        701,
        "ADMIN",
        "equip-0",
        {
            "origem_cep": "07000-000",
            "destino_cep": "12345-678",
            "volumes": volumes(),
        },
    )
    assert retorno == [cotacao()]
    cotar.assert_called_once()


def test_contratacao_persiste_envio_operacao_e_frete(monkeypatch, banco):
    retorno, contratador = contratar(monkeypatch, banco)
    contratador.assert_called_once()
    envios = listar_envios(os_id=701)
    operacoes = listar_operacoes_logisticas(source_type="OS", source_id=701)
    assert retorno["id"] == envios[0]["id"]
    assert envios[0]["provider_shipment_id"] == "pedido-123"
    assert envios[0]["valor_cobrado_cliente"] == 30
    assert operacoes[0]["state"] == OPERACAO_VINCULADO
    assert operacoes[0]["provider_operation_id"] == "pedido-123"

    with sqlite3.connect(banco) as conn:
        valor, adicionais_bruto = conn.execute(
            "SELECT valor_total, dados_adicionais FROM orcamentos_aguardo WHERE id=701"
        ).fetchone()
    adicionais = json.loads(adicionais_bruto)
    equipamento = adicionais["equipamentos"][0]
    assert valor == 130
    assert equipamento["frete"] == 30
    assert equipamento["logistica_envio_id"] == retorno["id"]
    assert equipamento["logistica_operation_id"] == retorno["operation_id"]
    assert equipamento["logistica_cotacao"]["service_id"] == 1


def test_reabertura_recupera_envio_e_valor(monkeypatch, banco):
    retorno, _ = contratar(monkeypatch, banco)
    estado = integracao.obter_estado_logistica_os(701, "ADMIN")
    assert estado["envios"][0]["id"] == retorno["id"]
    assert estado["equipamentos"][0]["frete"] == 30
    assert estado["equipamentos"][0]["logistica_envio_id"] == retorno["id"]


def test_contratacao_duplicada_nao_chama_provedor(monkeypatch, banco):
    _, contratador = contratar(monkeypatch, banco)
    with pytest.raises(integracao.ErroLogisticaOS, match="já possui envio"):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=contratador,
        )
    assert contratador.call_count == 1


def test_falha_externa_vira_pendente_e_bloqueia_retry(monkeypatch, banco):
    inserir_os(banco)
    contratador = Mock(side_effect=ErroProvedor("timeout externo"))
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=contratador,
        )
    operacoes = listar_operacoes_logisticas(source_type="OS", source_id=701)
    assert operacoes[0]["state"] == OPERACAO_PENDENTE_CONCILIACAO
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=contratador,
        )
    assert contratador.call_count == 1


def test_falha_persistencia_local_pos_provedor_exige_conciliacao(
    monkeypatch, banco
):
    inserir_os(banco)
    monkeypatch.setattr(
        integracao,
        "_persistir_resultado_externo",
        Mock(side_effect=sqlite3.OperationalError("database is locked")),
    )
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(return_value=resultado_externo()),
        )
    operacao = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    assert operacao["state"] == OPERACAO_PENDENTE_CONCILIACAO
    assert json.loads(operacao["payload_json"])["resultado_externo"][
        "provider_shipment_id"
    ] == "pedido-123"


def test_conciliacao_nao_chama_contratacao_externa(monkeypatch, banco):
    inserir_os(banco)
    contratador = Mock(side_effect=ErroProvedor("timeout"))
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=contratador,
        )
    monkeypatch.setattr(
        integracao,
        "rastrear_envio",
        Mock(return_value={
            "status": "CONTRATADO",
            "codigo_rastreio": "BR123",
            "eventos": [],
        }),
    )
    operacao = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    resultado = integracao.conciliar_contratacao_os(
        701,
        "ADMIN",
        operacao["operation_id"],
        "pedido-123",
        confirmado_por="ADMIN",
        justificativa="ID conferido no painel do provedor",
    )
    assert resultado["provider_shipment_id"] == "pedido-123"
    assert listar_envios(os_id=701)
    assert (
        listar_operacoes_logisticas(source_type="OS", source_id=701)[0]["state"]
        == OPERACAO_VINCULADO
    )
    assert contratador.call_count == 1


def test_conciliacao_preserva_custo_confirmado_salvo_no_payload(
    monkeypatch, banco
):
    inserir_os(banco)
    persistir_original = integracao._persistir_resultado_externo
    resultado_externo_confirmado = {
        **resultado_externo(),
        "custo_real_transportadora": 27.5,
        "custo_estimado": 25.5,
        "custo_confirmado_estado": "CONFIRMADO",
        "custo_confirmado_origem": "ORDER_INFO",
        "resultado_frete": 2.5,
    }
    monkeypatch.setattr(
        integracao,
        "_persistir_resultado_externo",
        Mock(side_effect=sqlite3.OperationalError("falha local")),
    )
    with pytest.raises(integracao.OperacaoPendenteConciliacao) as erro:
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(return_value=resultado_externo_confirmado),
        )
    monkeypatch.setattr(
        integracao, "_persistir_resultado_externo", persistir_original
    )
    monkeypatch.setattr(
        integracao,
        "rastrear_envio",
        Mock(return_value={
            "status": "CONTRATADO",
            "codigo_rastreio": "BR123",
            "eventos": [],
        }),
    )
    retorno = integracao.conciliar_contratacao_os(
        701,
        "ADMIN",
        erro.value.operation_id,
        "pedido-123",
        confirmado_por="ADMIN",
        justificativa="Custo confirmado no retorno original",
    )
    assert retorno["custo_estimado"] == 25.5
    assert retorno["custo_real_transportadora"] == 27.5
    assert retorno["custo_confirmado_estado"] == "CONFIRMADO"
    assert retorno["resultado_frete"] == 2.5


def test_cancelamento_local_pendente_exige_confirmacao_expressa(monkeypatch, banco):
    inserir_os(banco)
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(side_effect=ErroProvedor("timeout")),
        )
    operacao = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    with pytest.raises(integracao.ErroLogisticaOS, match="confirmação"):
        integracao.cancelar_reserva_pendente_os(
            701,
            "ADMIN",
            operacao["operation_id"],
            confirmado_sem_contratacao_externa=False,
        )
    integracao.cancelar_reserva_pendente_os(
        701,
        "ADMIN",
        operacao["operation_id"],
        confirmado_sem_contratacao_externa=True,
    )
    atual = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    assert atual["state"] == OPERACAO_CANCELADO


def test_rastreamento_atualiza_status_e_eventos_sem_duplicar(monkeypatch, banco):
    retorno, _ = contratar(monkeypatch, banco)
    rastrear = Mock(
        return_value={
            "status": "EM_TRANSITO",
            "codigo_rastreio": "BR999",
            "eventos": [
                {
                    "event_id": "evento-1",
                    "status": "EM_TRANSITO",
                    "payload": {"local": "SP"},
                }
            ],
        }
    )
    monkeypatch.setattr(integracao, "rastrear_envio", rastrear)
    integracao.consultar_rastreamento_os(701, "ADMIN", retorno["id"])
    integracao.consultar_rastreamento_os(701, "ADMIN", retorno["id"])
    with sqlite3.connect(banco) as conn:
        status, codigo = conn.execute(
            "SELECT status_envio, codigo_rastreio FROM envios WHERE id=?",
            (retorno["id"],),
        ).fetchone()
        eventos = conn.execute(
            "SELECT COUNT(*) FROM envios_eventos WHERE event_id='evento-1'"
        ).fetchone()[0]
    assert status == "EM_TRANSITO"
    assert codigo == "BR999"
    assert eventos == 1


def test_evento_provider_case_insensitive_nao_duplica(monkeypatch, banco):
    from core.logistica.repository import registrar_evento

    assert registrar_evento("SUPERFRETE", "evento-case", "A", "{}")
    assert not registrar_evento("superfrete", "evento-case", "A", "{}")


def test_evento_interno_nao_consulta_licenca(monkeypatch, banco):
    from core.logistica.repository import registrar_evento

    monkeypatch.setattr(
        "config.obter_status_acesso_centralizado",
        Mock(side_effect=AssertionError("licença não deveria ser consultada")),
    )
    assert registrar_evento(
        "superfrete", "evento-interno-sem-licenca", "A", "{}"
    )


def test_evento_legado_em_maiusculas_e_reconhecido(monkeypatch, banco):
    from core.logistica.repository import registrar_evento

    with sqlite3.connect(banco) as conn:
        conn.execute(
            """
            INSERT INTO envios_eventos
                (provider, event_id, status, payload_json, recebido_em, processado)
            VALUES ('SUPERFRETE', 'evento-legado', 'A', '{}', 'agora', 0)
            """
        )
        conn.commit()
    assert not registrar_evento(
        "superfrete", "evento-legado", "EM_TRANSITO", "{}"
    )
    with sqlite3.connect(banco) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM envios_eventos "
            "WHERE event_id='evento-legado'"
        ).fetchone()[0] == 1


def test_campos_insert_envio_nao_se_repetem():
    assert len(_CAMPOS_ENVIO) == len(set(_CAMPOS_ENVIO))
    assert _CAMPOS_ENVIO.count("custo_estimado") == 1


def test_envio_insercao_schema_legado_minimo(monkeypatch, tmp_path):
    caminho = tmp_path / "envio-legado-minimo.db"

    def abrir():
        return sqlite3.connect(caminho)

    monkeypatch.setattr(config, "get_db_connection", abrir)
    with abrir() as conn:
        conn.execute(
            """
            CREATE TABLE envios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                os_id INTEGER,
                provider TEXT NOT NULL DEFAULT '',
                provider_shipment_id TEXT
            )
            """
        )
        conn.commit()
    envio_id = criar_envio(
        {
            "os_id": 1,
            "provider": "SUPERFRETE",
            "provider_shipment_id": "legacy-1",
            "custo_estimado": 25.5,
        }
    )
    with abrir() as conn:
        row = conn.execute(
            "SELECT os_id, provider, provider_shipment_id FROM envios WHERE id=?",
            (envio_id,),
        ).fetchone()
    assert row == (1, "superfrete", "legacy-1")


def test_operacao_insercao_schema_legado_minimo(monkeypatch, tmp_path):
    caminho = tmp_path / "operacao-legado-minimo.db"

    def abrir():
        return sqlite3.connect(caminho)

    monkeypatch.setattr(config, "get_db_connection", abrir)
    with abrir() as conn:
        conn.execute(
            """
            CREATE TABLE operacoes_logisticas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_id TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL DEFAULT '',
                source_id INTEGER,
                provider TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'RASCUNHO'
            )
            """
        )
        conn.commit()
    operacao_id = "op-schema-minimo"
    criar_operacao_logistica(
        {
            "operation_id": operacao_id,
            "source_type": "OS",
            "source_id": 1,
            "provider": "SUPERFRETE",
        }
    )
    with abrir() as conn:
        row = conn.execute(
            """
            SELECT operation_id, provider, state
            FROM operacoes_logisticas WHERE operation_id=?
            """,
            (operacao_id,),
        ).fetchone()
    assert row == (operacao_id, "superfrete", "RASCUNHO")


def test_migracao_completa_schemas_logisticos_minimos(monkeypatch, tmp_path):
    caminho = tmp_path / "logistica-minima.db"

    def abrir():
        return sqlite3.connect(caminho)

    monkeypatch.setattr(config, "get_db_connection", abrir)
    with abrir() as conn:
        conn.execute(
            "CREATE TABLE envios (id INTEGER PRIMARY KEY AUTOINCREMENT)"
        )
        conn.execute(
            """
            CREATE TABLE operacoes_logisticas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_id TEXT NOT NULL UNIQUE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE envios_eventos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL DEFAULT '',
                event_id TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.commit()
    garantir_estrutura_logistica()
    with abrir() as conn:
        envios = {
            row[1] for row in conn.execute("PRAGMA table_info(envios)").fetchall()
        }
        operacoes = {
            row[1]
            for row in conn.execute(
                "PRAGMA table_info(operacoes_logisticas)"
            ).fetchall()
        }
        eventos = {
            row[1]
            for row in conn.execute(
                "PRAGMA table_info(envios_eventos)"
            ).fetchall()
        }
    assert {
        "os_id",
        "provider",
        "provider_shipment_id",
        "custo_estimado",
        "criado_em",
        "atualizado_em",
    }.issubset(envios)
    assert {
        "source_type",
        "source_id",
        "provider",
        "provider_operation_id",
        "equipamento_id",
        "criado_em",
        "atualizado_em",
    }.issubset(operacoes)
    assert {
        "status",
        "payload_json",
        "recebido_em",
        "processado",
    }.issubset(eventos)


def test_multiplos_equipamentos_exigem_selecao_e_contabilizam_uma_vez(banco):
    inserir_os(
        banco,
        equipamentos=[
            {
                "equipamento": "A",
                "defeito": "D1",
                "itens": [["SERVIÇO", "1", "100", "100", "ATIVO"]],
                "opcional": 0,
                "frete": 0,
                "desconto": 0,
                "prazo": "7 dias úteis",
                "obs": "",
            },
            {
                "equipamento": "B",
                "defeito": "D2",
                "itens": [["SERVIÇO", "1", "50", "50", "ATIVO"]],
                "opcional": 0,
                "frete": 0,
                "desconto": 0,
                "prazo": "7 dias úteis",
                "obs": "",
            },
        ],
    )
    with pytest.raises(integracao.ErroLogisticaOS, match="Selecione"):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            None,
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(return_value=resultado_externo()),
        )
    retorno = integracao.contratar_frete_os(
        701,
        "ADMIN",
        "equip-1",
        cotacao(),
        dados_envio(),
        30,
        contratador=Mock(return_value=resultado_externo()),
    )
    with sqlite3.connect(banco) as conn:
        total, adicionais_bruto = conn.execute(
            "SELECT valor_total, dados_adicionais FROM orcamentos_aguardo WHERE id=701"
        ).fetchone()
    equipamentos = json.loads(adicionais_bruto)["equipamentos"]
    assert retorno["id"]
    assert total == 180
    assert equipamentos[0]["frete"] == 0
    assert equipamentos[1]["frete"] == 30


def test_botao_frete_e_ultimo_do_menu_e_campo_unico():
    from pathlib import Path

    # FASE 6A: botão FRETE restaurado na sidebar da O.S. (abaixo de PRODUTOS),
    # conforme referência histórica 9d5d85cf — substitui a ausência anterior.
    texto = Path(__file__).parents[1].joinpath("tela_os.py").read_text(
        encoding="utf-8"
    )
    assert texto.count("command=self._abrir_logistica_compartilhada") == 1
    assert texto.count("command=self._abrir_frete_os") == 0
    assert 'text="🚚 FRS LOGÍSTICA"' not in texto
    assert texto.index("btn_produtos") < texto.index("self.btn_frete_os")
    assert texto.count("self.ent_frete = ctk.CTkEntry") == 1
    assert texto.count("_abrir_url_logistica") >= 1


def test_custo_provedor_e_repasse_cliente_ficam_separados(monkeypatch, banco):
    retorno, _ = contratar(monkeypatch, banco)
    envio = listar_envios(os_id=701)[0]
    estado = integracao.obter_estado_logistica_os(701, "ADMIN")
    equipamento = estado["equipamentos"][0]
    assert retorno["valor_cotado"] == 25.5
    assert envio["custo_real_transportadora"] == 25.5
    assert envio["valor_repassado_cliente"] == 30
    assert equipamento["frete"] == 30
    assert equipamento["logistica_custo_contratado"] == 25.5
    assert equipamento["logistica_valor_repassado"] == 30


def test_ajuste_repassado_autorizado_para_cima_e_para_baixo(monkeypatch, banco):
    inserir_os(banco)
    assert (
        integracao.validar_ajuste_valor_repassado_os(
            "ADMIN", 30, 40, "Ajuste comercial autorizado"
        )
        == 40
    )
    assert (
        integracao.validar_ajuste_valor_repassado_os(
            "OFICINA", 40, 20, "Desconto aprovado"
        )
        == 20
    )


def test_ajuste_repassado_nao_autorizado_ou_sem_motivo(monkeypatch, banco):
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda role: False)
    with pytest.raises(PermissionError):
        integracao.validar_ajuste_valor_repassado_os(
            "VENDEDOR", 30, 40, "Ajuste"
        )
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda role: True)
    with pytest.raises(integracao.ErroLogisticaOS, match="justificativa"):
        integracao.validar_ajuste_valor_repassado_os("ADMIN", 30, 40, "")


def test_ajuste_de_repasse_atualiza_envio_sem_alterar_custo(monkeypatch, banco):
    from core.os_service import salvar_os_completa

    retorno, _ = contratar(monkeypatch, banco)
    estado = integracao.obter_estado_logistica_os(701, "ADMIN")
    equipamentos = estado["equipamentos"]
    equipamentos[0]["frete"] = 40
    equipamentos[0]["logistica_valor_repassado"] = 40
    equipamentos[0]["logistica_ajustes"] = [
        {
            "valor_anterior": 30,
            "valor_novo": 40,
            "usuario": "ADMIN",
            "role": "ADMIN",
            "justificativa": "Ajuste autorizado",
        }
    ]
    salvar_os_completa(
        701,
        "CLIENTE",
        "11999999999",
        "Rua Teste, 10 - CEP 12345-678",
        equipamentos,
        status="APROVADO",
        logistica_revision_esperada=estado["logistica_revision"],
        logistica_role="ADMIN",
        logistica_usuario="ADMIN",
    )
    envio = listar_envios(os_id=701)[0]
    reaberto = integracao.obter_estado_logistica_os(701, "ADMIN")
    assert retorno["id"] == envio["id"]
    assert envio["valor_cotado"] == 25.5
    assert envio["custo_real_transportadora"] == 25.5
    assert envio["valor_repassado_cliente"] == 40
    assert envio["valor_cobrado_cliente"] == 40
    assert envio["resultado_frete"] == 14.5
    assert reaberto["equipamentos"][0]["frete"] == 40


@pytest.mark.parametrize(
    ("novo_valor", "margem_esperada"),
    [(20, -5.5), (25.5, 0)],
)
def test_ajuste_repasse_recalcula_margem_para_baixo(
    monkeypatch, banco, novo_valor, margem_esperada
):
    from core.os_service import salvar_os_completa

    contratar(monkeypatch, banco)
    estado = integracao.obter_estado_logistica_os(701, "ADMIN")
    equipamentos = estado["equipamentos"]
    anterior = float(equipamentos[0]["frete"])
    equipamentos[0]["frete"] = novo_valor
    equipamentos[0]["logistica_valor_repassado"] = novo_valor
    equipamentos[0]["logistica_ajustes"] = [
        {
            "valor_anterior": anterior,
            "valor_novo": novo_valor,
            "usuario": "ADMIN",
            "role": "ADMIN",
            "justificativa": "Ajuste para baixo",
        }
    ]
    salvar_os_completa(
        701,
        "CLIENTE",
        "11999999999",
        "Rua Teste, 10 - CEP 12345-678",
        equipamentos,
        status="APROVADO",
        logistica_revision_esperada=estado["logistica_revision"],
        logistica_role="ADMIN",
        logistica_usuario="ADMIN",
    )
    envio = listar_envios(os_id=701)[0]
    assert envio["resultado_frete"] == margem_esperada


def test_servico_bloqueia_ajuste_direto_sem_autorizacao(monkeypatch, banco):
    from core.os_service import salvar_os_completa

    contratar(monkeypatch, banco)
    estado = integracao.obter_estado_logistica_os(701, "ADMIN")
    equipamentos = estado["equipamentos"]
    equipamentos[0]["frete"] = 45
    equipamentos[0]["logistica_valor_repassado"] = 45
    equipamentos[0]["logistica_ajustes"] = [
        {
            "valor_anterior": 30,
            "valor_novo": 45,
            "usuario": "VENDEDOR",
            "role": "VENDEDOR",
            "justificativa": "Alteração sem permissão",
        }
    ]
    with pytest.raises(PermissionError, match="não autorizado"):
        salvar_os_completa(
            701,
            "CLIENTE",
            "11999999999",
            "Rua Teste, 10 - CEP 12345-678",
            equipamentos,
            status="APROVADO",
            logistica_revision_esperada=estado["logistica_revision"],
            logistica_role="VENDEDOR",
            logistica_usuario="VENDEDOR",
        )


def test_os_id_rejeita_fracao_booleano_e_string_invalida(banco):
    for valor in (701.9, True, False, "701.9", " 701 ", "abc", None):
        with pytest.raises(integracao.ErroLogisticaOS, match="inválido"):
            integracao.obter_estado_logistica_os(valor, "ADMIN")


def test_migracao_backfill_equipmentos_legados(monkeypatch, banco):
    inserir_os(banco, os_id=702)
    with sqlite3.connect(banco) as conn:
        adicionais = json.loads(
            conn.execute(
                "SELECT dados_adicionais FROM orcamentos_aguardo WHERE id=702"
            ).fetchone()[0]
        )
        adicionais["equipamentos"][0].pop("equipamento_id", None)
        conn.execute(
            "UPDATE orcamentos_aguardo SET dados_adicionais=? WHERE id=702",
            (json.dumps(adicionais),),
        )
        conn.commit()
    garantir_estrutura_logistica()
    primeiro = integracao.obter_estado_logistica_os(702, "ADMIN")
    primeiro_id = primeiro["equipamentos"][0]["equipamento_id"]
    garantir_estrutura_logistica()
    segundo = integracao.obter_estado_logistica_os(702, "ADMIN")
    assert primeiro_id
    assert segundo["equipamentos"][0]["equipamento_id"] == primeiro_id


def test_migracao_materializa_equipamento_totalmente_legado(monkeypatch, banco):
    inserir_os(banco, os_id=703)
    with sqlite3.connect(banco) as conn:
        adicionais = {"cliente_endereco": "Rua Antiga, CEP 12345-678", "frete": 0}
        conn.execute(
            "UPDATE orcamentos_aguardo SET dados_adicionais=? WHERE id=703",
            (json.dumps(adicionais),),
        )
        conn.commit()
    garantir_estrutura_logistica()
    estado = integracao.obter_estado_logistica_os(703, "ADMIN")
    assert len(estado["equipamentos"]) == 1
    assert estado["equipamentos"][0]["equipamento_id"]
    assert estado["equipamentos"][0]["equipamento"] == "CARRETILHA"


def test_reordenacao_preserva_vinculo_por_id_imutavel(monkeypatch, banco):
    inserir_os(
        banco,
        equipamentos=[
            {
                "equipamento": "A",
                "defeito": "D1",
                "itens": [["SERVIÇO", "1", "100", "100", "ATIVO"]],
            },
            {
                "equipamento": "B",
                "defeito": "D2",
                "itens": [["SERVIÇO", "1", "50", "50", "ATIVO"]],
            },
        ],
    )
    garantir_estrutura_logistica()
    estado = integracao.obter_estado_logistica_os(701, "ADMIN")
    id_b = estado["equipamentos"][1]["equipamento_id"]
    retorno = integracao.contratar_frete_os(
        701,
        "ADMIN",
        "equip-1",
        cotacao(),
        dados_envio(),
        30,
        contratador=Mock(return_value=resultado_externo()),
    )
    with sqlite3.connect(banco) as conn:
        adicionais = json.loads(
            conn.execute(
                "SELECT dados_adicionais FROM orcamentos_aguardo WHERE id=701"
            ).fetchone()[0]
        )
        adicionais["equipamentos"].reverse()
        conn.execute(
            "UPDATE orcamentos_aguardo SET dados_adicionais=? WHERE id=701",
            (json.dumps(adicionais),),
        )
        conn.commit()
    reaberto = integracao.obter_estado_logistica_os(701, "ADMIN")
    equipamento_b = next(
        eq for eq in reaberto["equipamentos"] if eq["equipamento_id"] == id_b
    )
    assert equipamento_b["equipamento"] == "B"
    assert equipamento_b["logistica_envio_id"] == retorno["id"]
    assert reaberto["envios"][0]["equipamento_id"] == id_b


def test_equipamento_com_envio_ativo_e_bloqueado_para_remocao(monkeypatch, banco):
    contratar(monkeypatch, banco)
    estado = integracao.obter_estado_logistica_os(701, "ADMIN")
    assert integracao.equipamento_tem_logistica_ativa(
        701, estado["equipamentos"][0]["equipamento_id"], "ADMIN"
    )


def _criar_operacao_interrompida(os_id, payload, operation_id):
    criar_operacao_logistica(
        {
            "operation_id": operation_id,
            "source_type": "OS",
            "source_id": os_id,
            "provider": "superfrete",
            "equipamento_id": payload["equipamento_id"],
            "payload_json": payload,
        }
    )
    avancar_operacao_logistica(operation_id, "COTADO")
    avancar_operacao_logistica(operation_id, OPERACAO_CARTA_INICIADA)


def test_reinicio_com_carta_iniciada_pode_conciliar_sem_nova_compra(
    monkeypatch, banco
):
    inserir_os(banco)
    garantir_estrutura_logistica()
    equipamento = integracao.obter_estado_logistica_os(701, "ADMIN")[
        "equipamentos"
    ][0]
    payload = {
        "os_id": 701,
        "equipamento_ref": "equip-0",
        "equipamento_id": equipamento["equipamento_id"],
        "equipamento_assinatura": equipamento["assinatura"],
        "os_revision": "",
        "cotacao": cotacao(),
        "volumes": volumes(),
        "valor_cobrado_cliente": 30,
        "destinatario": {"name": "Cliente", "postal_code": "12345-678"},
    }
    _criar_operacao_interrompida(701, payload, "op-carta-interrompida")
    monkeypatch.setattr(
        integracao,
        "rastrear_envio",
        Mock(return_value={
            "status": "CONTRATADO",
            "codigo_rastreio": "BR123",
            "eventos": [],
        }),
    )
    contratador = Mock()
    resultado = integracao.conciliar_contratacao_os(
        701,
        "ADMIN",
        "op-carta-interrompida",
        "pedido-interrompido",
        confirmado_por="ADMIN",
        justificativa="ID conferido no painel do provedor",
    )
    assert resultado["provider_shipment_id"] == "pedido-interrompido"
    assert not contratador.called
    assert listar_envios(os_id=701)


def test_falha_local_nao_vira_contratacao_incerta(monkeypatch, banco):
    inserir_os(banco)
    cotacao_invalida = {**cotacao(), "service_id": 0}
    contratador = Mock()
    with pytest.raises(integracao.ErroLogisticaOS, match="serviço válido"):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao_invalida,
            dados_envio(),
            30,
            contratador=contratador,
        )
    assert listar_operacoes_logisticas(source_type="OS", source_id=701) == []
    assert not contratador.called


def test_revogacao_durante_contratacao_os_fica_como_falha_local(
    monkeypatch, banco
):
    from core.logistica.acesso import (
        MENSAGEM_LICENCA_INATIVA,
        LicencaLogisticaInativa,
    )

    inserir_os(banco)
    with pytest.raises(
        LicencaLogisticaInativa, match=MENSAGEM_LICENCA_INATIVA
    ):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(side_effect=LicencaLogisticaInativa()),
        )
    operacao = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    payload = json.loads(operacao["payload_json"])
    assert operacao["state"] == "FALHA"
    assert "falha_local" in payload
    assert MENSAGEM_LICENCA_INATIVA in payload["falha_local"]


def test_falha_ao_registrar_pendencia_nao_e_mascarada(monkeypatch, banco):
    inserir_os(banco)
    monkeypatch.setattr(
        integracao,
        "avancar_operacao_logistica",
        Mock(side_effect=RuntimeError("database is locked")),
    )
    with pytest.raises(integracao.FalhaPersistirPendencia):
        integracao._marcar_pendente("inexistente", RuntimeError("timeout"))


def test_os_arquivada_durante_resposta_vai_para_conciliacao(monkeypatch, banco):
    inserir_os(banco)

    def contratar_e_arquivar(envio):
        with sqlite3.connect(banco) as conn:
            conn.execute(
                "UPDATE orcamentos_aguardo SET status='EXCLUIDO' WHERE id=701"
            )
            conn.commit()
        return resultado_externo()

    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=contratar_e_arquivar,
        )
    operacao = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    assert operacao[
        "state"
    ] == OPERACAO_PENDENTE_CONCILIACAO
    monkeypatch.setattr(
        integracao,
        "rastrear_envio",
        Mock(return_value={
            "status": "CONTRATADO",
            "codigo_rastreio": "BR123",
            "eventos": [],
        }),
    )
    conciliado = integracao.conciliar_contratacao_os(
        701,
        "ADMIN",
        operacao["operation_id"],
        "pedido-123",
        confirmado_por="ADMIN",
        justificativa="ID conferido após arquivamento",
    )
    assert conciliado["financeiro_atualizado"] is False
    with sqlite3.connect(banco) as conn:
        valor, adicionais = conn.execute(
            "SELECT valor_total, dados_adicionais "
            "FROM orcamentos_aguardo WHERE id=701"
        ).fetchone()
    assert valor == 100
    assert json.loads(adicionais)["equipamentos"][0]["frete"] == 0
    assert listar_envios(os_id=701)
    assert listar_operacoes_logisticas(source_type="OS", source_id=701)[
        0
    ]["state"] == OPERACAO_VINCULADO
    rastreado = integracao.consultar_rastreamento_os(
        701, "ADMIN", conciliado["id"]
    )
    assert rastreado["codigo_rastreio"] == "BR123"


def test_os_arquivada_nao_aceita_nova_contratacao(monkeypatch, banco):
    inserir_os(banco)
    with sqlite3.connect(banco) as conn:
        conn.execute(
            "UPDATE orcamentos_aguardo SET status='EXCLUIDO' WHERE id=701"
        )
        conn.commit()
    contratador = Mock()
    with pytest.raises(integracao.ErroLogisticaOS, match="arquivada"):
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=contratador,
        )
    assert not contratador.called


def test_mesmo_id_externo_nao_vincula_duas_os(monkeypatch, banco):
    contratar(monkeypatch, banco)
    inserir_os(banco, os_id=702)
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            702,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(return_value=resultado_externo()),
        )
    assert listar_envios(os_id=702) == []
    assert all(
        envio["provider_shipment_id"] != "pedido-123"
        for envio in listar_envios(os_id=702)
    )


@pytest.mark.parametrize("provider_legado", ["SUPERFRETE", "SuperFrete"])
def test_provider_historico_case_insensitive_impede_reuso(
    monkeypatch, banco, provider_legado
):
    contratar(monkeypatch, banco)
    with sqlite3.connect(banco) as conn:
        conn.execute("UPDATE envios SET provider=?", (provider_legado,))
        conn.commit()
    inserir_os(banco, os_id=702)
    with pytest.raises(integracao.OperacaoPendenteConciliacao):
        integracao.contratar_frete_os(
            702,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(return_value=resultado_externo()),
        )
    assert listar_envios(os_id=702) == []


def test_conciliacao_sem_confirmacao_humana_auditavel_e_bloqueada(
    monkeypatch, banco
):
    inserir_os(banco)
    with pytest.raises(integracao.OperacaoPendenteConciliacao) as erro:
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(side_effect=ErroProvedor("timeout")),
        )
    monkeypatch.setattr(
        integracao,
        "rastrear_envio",
        Mock(return_value={"status": "CONTRATADO", "eventos": []}),
    )
    with pytest.raises(integracao.ErroLogisticaOS, match="justificativa"):
        integracao.conciliar_contratacao_os(
            701, "ADMIN", erro.value.operation_id, "pedido-123"
        )


def test_vinculo_concorrente_do_mesmo_id_externo_aceita_apenas_um(
    monkeypatch, banco
):
    inserir_os(banco, os_id=701)
    inserir_os(banco, os_id=702)
    barreira = threading.Barrier(2)
    resultados = []
    erros = []

    def worker(os_id):
        def contratador(_envio):
            barreira.wait()
            return resultado_externo()

        try:
            resultados.append(
                integracao.contratar_frete_os(
                    os_id,
                    "ADMIN",
                    "equip-0",
                    cotacao(),
                    dados_envio(),
                    30,
                    contratador=contratador,
                )
            )
        except Exception as exc:
            erros.append(exc)

    threads = [
        threading.Thread(target=worker, args=(701,)),
        threading.Thread(target=worker, args=(702,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with sqlite3.connect(banco) as conn:
        vinculados = conn.execute(
            "SELECT os_id FROM envios "
            "WHERE provider='superfrete' AND provider_shipment_id='pedido-123'"
        ).fetchall()
    assert len(resultados) == 1
    assert len(erros) == 1
    assert len(vinculados) == 1


def test_cancelamento_local_nao_apaga_registro_externo_pendente(monkeypatch, banco):
    inserir_os(banco)
    with pytest.raises(integracao.OperacaoPendenteConciliacao) as erro:
        integracao.contratar_frete_os(
            701,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(side_effect=ErroProvedor("timeout")),
        )
    integracao.cancelar_reserva_pendente_os(
        701,
        "ADMIN",
        erro.value.operation_id,
        confirmado_sem_contratacao_externa=True,
    )
    operacao = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    payload = json.loads(operacao["payload_json"])
    assert operacao["state"] == OPERACAO_CANCELADO
    assert "cancelamento_externo_confirmado" not in payload


def test_concorrencia_optimista_bloqueia_janela_antiga(monkeypatch, banco):
    from core.os_service import salvar_os_completa

    inserir_os(banco)
    equipamentos = integracao.obter_estado_logistica_os(701, "ADMIN")[
        "equipamentos"
    ]
    primeira = salvar_os_completa(
        701,
        "CLIENTE",
        "11999999999",
        "Rua Teste, 10 - CEP 12345-678",
        equipamentos,
        status="APROVADO",
        logistica_revision_esperada="",
    )
    revisao_nova = json.loads(primeira["dados_adicionais"])["logistica_revision"]
    assert revisao_nova
    with pytest.raises(ValueError, match="outra janela"):
        salvar_os_completa(
            701,
            "CLIENTE ALTERADO",
            "11999999999",
            "Rua Teste, 10 - CEP 12345-678",
            equipamentos,
            status="APROVADO",
            logistica_revision_esperada="",
        )


def test_migracao_preserva_duplicidade_antiga_sem_apagar_dados(
    monkeypatch, tmp_path
):
    caminho = tmp_path / "legado-duplicado.db"

    def abrir():
        return sqlite3.connect(caminho)

    monkeypatch.setattr(config, "get_db_connection", abrir)
    with abrir() as conn:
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
        conn.executemany(
            """
            INSERT INTO envios
                (os_id, provider, provider_shipment_id, payload_json)
            VALUES (?, 'superfrete', 'pedido-duplicado', '{}')
            """,
            [(10,), (11,)],
        )
        conn.commit()
    garantir_estrutura_logistica()
    with abrir() as conn:
        quantidade = conn.execute(
            "SELECT COUNT(*) FROM envios WHERE provider_shipment_id='pedido-duplicado'"
        ).fetchone()[0]
        alerta = conn.execute(
            "SELECT severidade FROM logistica_alertas_integridade "
            "WHERE chave='duplicidade-envio-externo'"
        ).fetchone()
        indice_unico = conn.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type='index' AND name='ux_envios_provider_shipment'"
        ).fetchone()
    assert quantidade == 2
    assert alerta and alerta[0] == "CRITICA"
    assert indice_unico is None
    with pytest.raises(ValueError, match="ambíguos"):
        verificar_envio_externo_livre(
            "superfrete", "pedido-duplicado", 12
        )


def test_migracao_mista_preserva_invalidos_e_processa_validos(
    monkeypatch, banco
):
    inserir_os(banco, os_id=703)
    inserir_os(banco, os_id=704)
    with sqlite3.connect(banco) as conn:
        conn.execute(
            "UPDATE orcamentos_aguardo SET dados_adicionais=? WHERE id=703",
            ("{json-invalido",),
        )
        adicionais = {
            "equipamentos": [
                {
                    "equipamento": "B",
                    "defeito": "D",
                    "itens": [],
                    "frete": "valor-invalido",
                    "logistica_envio_id": "id-invalido",
                }
            ]
        }
        conn.execute(
            "UPDATE orcamentos_aguardo SET dados_adicionais=? WHERE id=704",
            (json.dumps(adicionais),),
        )
        conn.commit()
    garantir_estrutura_logistica()
    with sqlite3.connect(banco) as conn:
        invalido = conn.execute(
            "SELECT dados_adicionais FROM orcamentos_aguardo WHERE id=703"
        ).fetchone()[0]
        valido = json.loads(
            conn.execute(
                "SELECT dados_adicionais FROM orcamentos_aguardo WHERE id=704"
            ).fetchone()[0]
        )
        alertas = conn.execute(
            "SELECT chave FROM logistica_alertas_integridade "
            "WHERE chave LIKE 'backfill-os-703%' OR chave LIKE 'backfill-os-704%'"
        ).fetchall()
    assert invalido == "{json-invalido"
    assert valido["equipamentos"][0]["frete"] == "valor-invalido"
    assert valido["equipamentos"][0]["equipamento_id"]
    assert alertas


def test_custo_estimado_nao_e_apresentado_como_confirmado(monkeypatch, banco):
    inserir_os(banco)
    resultado = dict(resultado_externo())
    resultado.pop("custo_real_transportadora")
    resultado.pop("resultado_frete")
    retorno = integracao.contratar_frete_os(
        701,
        "ADMIN",
        "equip-0",
        cotacao(),
        dados_envio(),
        30,
        contratador=Mock(return_value=resultado),
    )
    assert retorno["custo_estimado"] == 25.5
    assert retorno["custo_real_transportadora"] == 0
    assert retorno["custo_confirmado_estado"] == "NAO_INFORMADO"
    assert retorno["resultado_frete"] == 0


def test_custo_final_diferente_da_cotacao_e_persistido(monkeypatch, banco):
    inserir_os(banco)
    resultado = dict(resultado_externo())
    resultado["custo_real_transportadora"] = 27.5
    resultado["resultado_frete"] = 2.5
    retorno = integracao.contratar_frete_os(
        701,
        "ADMIN",
        "equip-0",
        cotacao(),
        dados_envio(),
        30,
        contratador=Mock(return_value=resultado),
    )
    assert retorno["valor_cotado"] == 25.5
    assert retorno["custo_estimado"] == 25.5
    assert retorno["custo_real_transportadora"] == 27.5
    assert retorno["resultado_frete"] == 2.5


@pytest.mark.parametrize(
    ("modulo_nome", "provider_nome", "info"),
    [
        ("superfrete", "superfrete", {"price": 27.5, "tracking": "SF1"}),
        (
            "melhor_envio",
            "melhor_envio",
            {"custom_price": 27.5, "tracking": "ME1"},
        ),
    ],
)
def test_adaptadores_diferenciam_custo_estimado_e_confirmado(
    monkeypatch, modulo_nome, provider_nome, info
):
    monkeypatch.setattr(
        config,
        "obter_status_acesso_centralizado",
        lambda: {
            "licenca_ativa": True,
            "bloqueada": False,
            "tipo": "MENSAL",
        },
    )
    if modulo_nome == "superfrete":
        import core.logistica.providers.superfrete as modulo

        respostas = [
            {"id": "pedido-final"},
            {},
            {"url": "https://etiqueta"},
            info,
        ]
        provedor = modulo.SuperFreteProvedor()
    else:
        import core.logistica.providers.melhor_envio as modulo

        respostas = [
            {"id": "pedido-final"},
            {},
            {"pedido-final": {"status": True}},
            "https://etiqueta.pdf",
            info,
        ]
        provedor = modulo.MelhorEnvioProvedor()
    monkeypatch.setattr(
        provedor, "_headers", Mock(return_value=("token", "OficinaPesca"))
    )
    respostas = iter(respostas)
    monkeypatch.setattr(modulo, "requisitar_json", lambda *_args, **_kwargs: next(respostas))
    envio = {
        "cotacao": {
            "service_id": 1,
            "valor_cotado": 25.5,
            "transportadora": "T",
            "servico": "S",
            "volumes_cotados": volumes(),
            "provider": provider_nome,
            "origem_cep": "07000000",
            "destino_cep": "12345678",
            "valor_segurado": 0,
        },
        "volumes": volumes(),
        "remetente": {"name": "Oficina", "postal_code": "07000-000"},
        "destinatario": {"name": "Cliente", "postal_code": "12345-678"},
        "valor_cobrado_cliente": 30,
    }
    resultado = provedor.criar_etiqueta(envio)
    assert resultado["provider"] == provider_nome
    assert resultado["custo_estimado"] == 25.5
    assert resultado["custo_real_transportadora"] == 27.5
    assert resultado["custo_confirmado_estado"] == "CONFIRMADO"
    assert resultado["resultado_frete"] == 2.5


@pytest.mark.parametrize("provider_nome", ["superfrete", "melhor_envio"])
def test_adaptadores_sem_preco_final_nao_inferem_custo(
    monkeypatch, provider_nome
):
    monkeypatch.setattr(
        config,
        "obter_status_acesso_centralizado",
        lambda: {
            "licenca_ativa": True,
            "bloqueada": False,
            "tipo": "MENSAL",
        },
    )
    if provider_nome == "superfrete":
        import core.logistica.providers.superfrete as modulo

        respostas = [
            {"id": "pedido-sem-custo"},
            {},
            {"url": "https://etiqueta"},
            {"status": "contratado", "tracking": "SF1"},
        ]
        provedor = modulo.SuperFreteProvedor()
    else:
        import core.logistica.providers.melhor_envio as modulo

        respostas = [
            {"id": "pedido-sem-custo"},
            {},
            {"pedido-sem-custo": {"status": True}},
            "https://etiqueta.pdf",
            {"status": "contratado", "tracking": "ME1"},
        ]
        provedor = modulo.MelhorEnvioProvedor()
    monkeypatch.setattr(
        provedor, "_headers", Mock(return_value=("token", "OficinaPesca"))
    )
    respostas = iter(respostas)
    monkeypatch.setattr(modulo, "requisitar_json", lambda *_args, **_kwargs: next(respostas))
    resultado = provedor.criar_etiqueta(
        {
            "cotacao": {
                "service_id": 1,
                "valor_cotado": 25.5,
                "volumes_cotados": volumes(),
                "provider": provider_nome,
                "origem_cep": "07000000",
                "destino_cep": "12345678",
                "valor_segurado": 0,
            },
            "volumes": volumes(),
            "remetente": {"postal_code": "07000-000"},
            "destinatario": {"postal_code": "12345-678"},
            "valor_cobrado_cliente": 30,
        }
    )
    assert resultado["custo_estimado"] == 25.5
    assert resultado["custo_real_transportadora"] == 0
    assert resultado["custo_confirmado_estado"] == "NAO_INFORMADO"
    assert resultado["resultado_frete"] is None


def _criar_reserva_pendente_para_handler(banco, os_id=701):
    inserir_os(banco, os_id=os_id)
    with pytest.raises(integracao.OperacaoPendenteConciliacao) as erro:
        integracao.contratar_frete_os(
            os_id,
            "ADMIN",
            "equip-0",
            cotacao(),
            dados_envio(),
            30,
            contratador=Mock(side_effect=ErroProvedor("timeout sintético")),
        )
    return erro.value.operation_id


def _tela_os_sem_tk():
    from types import MethodType, SimpleNamespace

    import tela_os

    tela = SimpleNamespace(
        _orcamento_em_edicao=True,
        num_oc=701,
        master=SimpleNamespace(role="ADMIN"),
    )
    tela._cancelar_reserva_logistica = MethodType(
        tela_os.FrmOS._cancelar_reserva_logistica, tela
    )
    return tela, tela_os


def _estado_operacao(operation_id):
    return integracao.obter_operacao_logistica(operation_id)


def test_handler_os_bloqueia_cancelamento_com_envio_vinculado(monkeypatch, banco):
    retorno, _ = contratar(monkeypatch, banco)
    operacao_antes = listar_operacoes_logisticas(source_type="OS", source_id=701)[0]
    tela, tela_os = _tela_os_sem_tk()
    avisos = []
    cancelar = Mock()
    confirmacao = Mock(return_value=True)
    monkeypatch.setattr(
        tela_os.messagebox,
        "showwarning",
        lambda *a, **k: avisos.append(a[1]),
    )
    monkeypatch.setattr(tela_os.messagebox, "askyesno", confirmacao)
    monkeypatch.setattr(integracao, "cancelar_reserva_pendente_os", cancelar)

    tela_os.FrmOS._cancelar_reserva_pendente_os(tela)

    assert retorno["id"] > 0
    assert len(listar_envios(os_id=701)) == 1
    assert "envio vinculado" in avisos[0].lower()
    confirmacao.assert_not_called()
    cancelar.assert_not_called()
    assert (
        _estado_operacao(operacao_antes["operation_id"])["state"]
        == OPERACAO_VINCULADO
    )


def test_handler_os_preserva_reserva_quando_usuario_recusa_confirmacao(monkeypatch, banco):
    operation_id = _criar_reserva_pendente_para_handler(banco)
    tela, tela_os = _tela_os_sem_tk()
    cancelar = Mock()
    monkeypatch.setattr(tela_os.messagebox, "askyesno", lambda *a, **k: False)
    monkeypatch.setattr(integracao, "cancelar_reserva_pendente_os", cancelar)

    tela_os.FrmOS._cancelar_reserva_pendente_os(tela)

    cancelar.assert_not_called()
    assert _estado_operacao(operation_id)["state"] == OPERACAO_PENDENTE_CONCILIACAO


def test_handler_os_cancela_reserva_apos_confirmacao(monkeypatch, banco):
    operation_id = _criar_reserva_pendente_para_handler(banco)
    tela, tela_os = _tela_os_sem_tk()
    mensagens = []
    monkeypatch.setattr(tela_os.messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(
        tela_os.messagebox,
        "showinfo",
        lambda *a, **k: mensagens.append(a[1]),
    )

    tela_os.FrmOS._cancelar_reserva_pendente_os(tela)

    atual = _estado_operacao(operation_id)
    assert atual["state"] == OPERACAO_CANCELADO
    payload = json.loads(atual["payload_json"])
    assert payload["cancelamento_local_confirmado_em"]
    assert payload["cancelamento_local_motivo"]
    assert "cancelada" in mensagens[0].lower()


def test_handler_os_bloqueia_reserva_quando_licenca_esta_inativa(monkeypatch, banco):
    operation_id = _criar_reserva_pendente_para_handler(banco)
    tela, tela_os = _tela_os_sem_tk()
    avisos = []
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda _role: False)
    monkeypatch.setattr(
        tela_os.messagebox,
        "showwarning",
        lambda *a, **k: avisos.append(a[1]),
    )

    tela_os.FrmOS._cancelar_reserva_pendente_os(tela)

    assert avisos
    assert "licen" in avisos[0].lower()
    assert _estado_operacao(operation_id)["state"] == OPERACAO_PENDENTE_CONCILIACAO


def test_handler_os_falha_inesperada_preserva_reserva(monkeypatch, banco):
    operation_id = _criar_reserva_pendente_para_handler(banco)
    tela, tela_os = _tela_os_sem_tk()
    erros = []
    monkeypatch.setattr(tela_os.messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(
        tela_os.messagebox,
        "showerror",
        lambda *a, **k: erros.append(a[1]),
    )
    monkeypatch.setattr(
        integracao,
        "avancar_operacao_logistica",
        Mock(side_effect=RuntimeError("falha sintética de persistência")),
    )

    tela_os.FrmOS._cancelar_reserva_pendente_os(tela)

    assert "falha sintética de persistência" in erros[0]
    assert _estado_operacao(operation_id)["state"] == OPERACAO_PENDENTE_CONCILIACAO
