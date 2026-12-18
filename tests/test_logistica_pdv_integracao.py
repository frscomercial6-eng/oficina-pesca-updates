# -*- coding: utf-8 -*-
import json
import multiprocessing
import sqlite3
from unittest.mock import Mock

import pytest

import config
import core.logistica.pdv_integration as integracao
from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.providers.base import ErroProvedor, ErroProvedorLocal
from core.logistica.repository import (
    listar_envios,
    listar_operacoes_logisticas,
)
from core.logistica.service import (
    OPERACAO_CARTA_INICIADA,
    OPERACAO_ETIQUETA_GERADA,
    OPERACAO_PENDENTE_CONCILIACAO,
    OPERACAO_FALHA,
)


def _processo_claim_pdv(caminho, acao, draft, owner, dados, fila):
    import config
    import core.logistica.pdv_integration as modulo

    def abrir():
        return sqlite3.connect(caminho)

    config.get_db_connection = abrir
    modulo.pode_acessar_logistica = lambda _role: True
    try:
        if acao == "claim":
            fila.put(
                ("ok", modulo.reivindicar_rascunho_persistente(draft, owner))
            )
            return
        if acao == "release":
            fila.put(
                (
                    "ok",
                    modulo.liberar_claim_pdv(
                        draft,
                        dados["owner_token"],
                        dados["fencing_version"],
                    ),
                )
            )
            return
        if acao == "stale":
            operacao = modulo.listar_operacoes_logisticas(
                source_type="PDV"
            )[0]
            bloqueios = {}
            chamadas = [
                (
                    "checkpoint",
                    lambda: modulo.registrar_checkpoint_pdv(
                        operacao["operation_id"],
                        "CONSULTA_INICIADA",
                        {},
                        claim=dados,
                    ),
                ),
                (
                    "frete",
                    lambda: modulo.atualizar_valor_frete_pdv(
                        operacao["operation_id"],
                        50,
                        claim_token=dados["owner_token"],
                        claim_fencing_version=dados["fencing_version"],
                    ),
                ),
                (
                    "resultado",
                    lambda: modulo._persistir_resultado_pdv(
                        operacao["operation_id"],
                        json.loads(operacao["payload_json"]),
                        resultado_externo(),
                        dados,
                    ),
                ),
                (
                    "conciliacao",
                    lambda: modulo.conciliar_contratacao_pdv(
                        operacao["operation_id"],
                        "pedido-pdv-123",
                        "ADMIN",
                        confirmado_por="stale",
                        justificativa="teste",
                        rastreador=lambda _envio: {},
                        claim_token=dados["owner_token"],
                        claim_fencing_version=dados["fencing_version"],
                    ),
                ),
            ]
            for nome, chamada in chamadas:
                try:
                    chamada()
                except modulo.ErroLogisticaPDV:
                    bloqueios[nome] = True
                else:
                    bloqueios[nome] = False
            payload = json.loads(operacao["payload_json"])
            venda = {
                "operation_id": draft,
                "draft_operation_id": draft,
                "frete_modalidade": "TRANSPORTADORA",
                "frete_operation_id": operacao["operation_id"],
                "frete_envio_id": 1,
                "frete_context_hash": operacao["draft_context_hash"],
                "frete_contexto": payload["draft_context"],
                "frete_claim_token": dados["owner_token"],
                "frete_claim_version": dados["fencing_version"],
                "frete": payload["valor_cobrado_cliente"],
                "items": payload["draft_snapshot"].get("items", []),
                "cliente": "Cliente",
                "orcamento_vinculado": {"cliente_id": 1},
                "cliente_id": 1,
            }
            try:
                with abrir() as conn:
                    modulo.validar_finalizacao_pdv(conn, venda)
            except modulo.ErroLogisticaPDV:
                bloqueios["finalizacao"] = True
            else:
                bloqueios["finalizacao"] = False
            fila.put(("ok", bloqueios))
            return
        if acao == "nova_contratacao":
            chamado = {"externo": False}

            def contratador(_envio):
                chamado["externo"] = True
                return resultado_externo()

            try:
                modulo.contratar_frete_pdv(
                    "ADMIN",
                    cotacao(),
                    volumes(),
                    "07000-000",
                    "12345-678",
                    30,
                    draft_operation_id=draft,
                    draft_snapshot={"items": []},
                    claim_owner_id=owner,
                    claim_token=dados["owner_token"],
                    claim_fencing_version=dados["fencing_version"],
                    destinatario_dados={
                        "nome": "Cliente PDV",
                        "telefone": "11999999999",
                        "cep": "12345678",
                        "rua": "Rua Teste",
                        "numero": "10",
                        "bairro": "Centro",
                        "cidade": "São Paulo",
                        "estado": "SP",
                    },
                    contratador=contratador,
                )
            except modulo.OperacaoPendenteConciliacaoPDV:
                fila.put(("ok", {"externo": chamado["externo"]}))
            else:
                fila.put(("erro", {"externo": chamado["externo"]}))
            return
        fila.put(("erro", f"Ação desconhecida: {acao}"))
    except BaseException as exc:
        fila.put(("erro", f"{exc.__class__.__name__}: {exc}"))


def _executar_processo_pdv(caminho, acao, draft, owner, dados=None):
    contexto = multiprocessing.get_context("spawn")
    fila = contexto.Queue()
    processo = contexto.Process(
        target=_processo_claim_pdv,
        args=(str(caminho), acao, draft, owner, dados or {}, fila),
    )
    processo.start()
    processo.join(20)
    if processo.is_alive():
        processo.terminate()
        processo.join()
        pytest.fail(f"Processo PDV excedeu o prazo na ação {acao}.")
    assert processo.exitcode == 0
    return fila.get(timeout=2)


@pytest.fixture
def banco(monkeypatch, tmp_path):
    caminho = tmp_path / "oficina-logistica-pdv.db"

    def abrir():
        return sqlite3.connect(caminho)

    monkeypatch.setattr(config, "get_db_connection", abrir)
    monkeypatch.setattr(integracao, "pode_acessar_logistica", lambda _role: True)
    integracao._RASCUNHOS_REIVINDICADOS.clear()
    with abrir() as conn:
        conn.execute(
            "CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)"
        )
    garantir_estrutura_logistica()
    return caminho


def cotacao():
    return {
        "provider": "superfrete",
        "provider_quote_id": "quote-1",
        "transportadora": "Transportadora A",
        "servico": "SEDEX",
        "valor_cotado": 25.5,
        "prazo_dias": 3,
        "service_id": 2,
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


def resultado_externo():
    return {
        "provider": "superfrete",
        "provider_shipment_id": "pedido-pdv-123",
        "transportadora": "Transportadora A",
        "servico": "SEDEX",
        "codigo_rastreio": "BR123",
        "tracking_url": "https://label.test/123",
        "valor_cotado": 25.5,
        "valor_cobrado_cliente": 30,
        "custo_real_transportadora": 25.5,
        "custo_confirmado_estado": "CONFIRMADO",
        "custo_confirmado_origem": "ORDER_INFO",
        "resultado_frete": 4.5,
        "status_envio": "CONTRATADO",
    }


def contratar(contratador, draft="draft-pdv-1"):
    return integracao.contratar_frete_pdv(
        "ADMIN",
        cotacao(),
        volumes(),
        "07000-000",
        "12345-678",
        30,
        draft_operation_id=draft,
        draft_snapshot={
            "draft_operation_id": draft,
            "items": [{"produto_id": 1, "nome": "Item", "quantidade": 1}],
        },
        claim_owner_id=f"owner-{draft}",
        cliente_id=1,
        destinatario_dados={
            "cliente_id": 1,
            "nome": "Cliente PDV",
            "telefone": "11999999999",
            "cpf_cnpj": "12345678900",
            "cep": "12345678",
            "rua": "Rua Teste",
            "numero": "10",
            "bairro": "Centro",
            "cidade": "São Paulo",
            "estado": "SP",
        },
        contratador=contratador,
    )


def test_reserva_e_persistida_antes_da_chamada_externa(banco):
    def contratador(_envio):
        operacoes = listar_operacoes_logisticas(source_type="PDV")
        assert len(operacoes) == 1
        assert operacoes[0]["state"] == OPERACAO_CARTA_INICIADA
        assert operacoes[0]["source_id"] is None
        assert listar_envios(source_type="PDV") == []
        return resultado_externo()

    retorno = contratar(contratador)

    assert retorno["envio_id"] > 0
    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    assert operacao["state"] == OPERACAO_ETIQUETA_GERADA
    assert operacao["source_id"] is None
    assert operacao["provider_operation_id"] == "pedido-pdv-123"
    assert operacao["draft_operation_id"] == "draft-pdv-1"
    assert operacao["draft_context_hash"]


def test_licenca_inativa_bloqueia_reserva_e_chamada_externa(
    banco, monkeypatch
):
    monkeypatch.setattr(
        integracao, "pode_acessar_logistica", lambda _role: False
    )
    contratador = Mock()

    with pytest.raises(integracao.LicencaLogisticaInativa):
        contratar(contratador)

    contratador.assert_not_called()
    assert listar_operacoes_logisticas(source_type="PDV") == []


def test_timeout_fica_pendente_e_bloqueia_retry(banco):
    contratador = Mock(side_effect=ErroProvedor("timeout"))

    with pytest.raises(
        integracao.OperacaoPendenteConciliacaoPDV,
        match="resposta do provedor ficou incerta",
    ):
        contratar(contratador)

    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    assert operacao["state"] == OPERACAO_PENDENTE_CONCILIACAO
    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV):
        contratar(contratador)
    assert contratador.call_count == 1


def test_erro_local_antes_do_efeito_externo_vira_falha(banco):
    contratador = Mock(
        side_effect=ErroProvedorLocal("volumes divergentes")
    )

    with pytest.raises(ErroProvedorLocal, match="divergentes"):
        contratar(contratador)

    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    assert operacao["state"] == OPERACAO_FALHA
    assert operacao["provider_operation_id"] == ""
    assert listar_envios(source_type="PDV") == []


def test_falha_persistencia_pos_resposta_preserva_resultado(banco, monkeypatch):
    monkeypatch.setattr(
        integracao,
        "_persistir_resultado_pdv",
        Mock(side_effect=sqlite3.OperationalError("database is locked")),
    )

    with pytest.raises(
        integracao.OperacaoPendenteConciliacaoPDV
    ) as erro:
        contratar(Mock(return_value=resultado_externo()))

    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    payload = json.loads(operacao["payload_json"])
    assert operacao["operation_id"] == erro.value.operation_id
    assert operacao["state"] == OPERACAO_PENDENTE_CONCILIACAO
    assert payload["resultado_externo"]["provider_shipment_id"] == (
        "pedido-pdv-123"
    )


def test_operacao_pode_ser_recuperada_sem_chamada_externa(banco):
    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV):
        contratar(Mock(side_effect=ErroProvedor("conexão perdida")))

    recuperado = integracao.obter_estado_logistica_pdv("draft-pdv-1")

    assert recuperado["state"] == OPERACAO_PENDENTE_CONCILIACAO
    assert recuperado["envio"] is None
    assert recuperado["payload"]["cotacao"]["provider"] == "superfrete"


def test_conciliacao_pdv_nao_contrata_novamente(banco):
    contratador = Mock(side_effect=ErroProvedor("timeout após checkout"))
    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV) as erro:
        contratar(contratador)
    rastreador = Mock(
        return_value={
            "provider": "superfrete",
            "provider_shipment_id": "pedido-pdv-123",
            "status": "CONTRATADO",
            "codigo_rastreio": "BR123",
            "eventos": [],
        }
    )

    retorno = integracao.conciliar_contratacao_pdv(
        erro.value.operation_id,
        "pedido-pdv-123",
        "ADMIN",
        confirmado_por="operador",
        justificativa="ID confirmado no painel",
        rastreador=rastreador,
        claim_token=erro.value.claim["owner_token"],
        claim_fencing_version=erro.value.claim["fencing_version"],
    )

    assert retorno["envio_id"] > 0
    assert contratador.call_count == 1
    rastreador.assert_called_once()
    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    assert operacao["state"] == OPERACAO_ETIQUETA_GERADA
    assert operacao["source_id"] is None
    assert listar_envios(source_type="PDV")[0]["operation_id"] == (
        operacao["operation_id"]
    )
    retorno_repetido = integracao.conciliar_contratacao_pdv(
        erro.value.operation_id,
        "pedido-pdv-123",
        "ADMIN",
        confirmado_por="operador",
        justificativa="Confirmação repetida",
        rastreador=Mock(
            return_value={
                "provider": "superfrete",
                "provider_shipment_id": "pedido-pdv-123",
                "status": "CONTRATADO",
                "codigo_rastreio": "BR123",
                "eventos": [],
            }
        ),
        claim_token=erro.value.claim["owner_token"],
        claim_fencing_version=erro.value.claim["fencing_version"],
    )
    assert retorno_repetido["envio_id"] == retorno["envio_id"]
    assert len(listar_envios(source_type="PDV")) == 1
    assert contratador.call_count == 1


def test_conciliacao_exige_confirmacao_auditavel(banco):
    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV) as erro:
        contratar(Mock(side_effect=ErroProvedor("timeout")))

    with pytest.raises(integracao.ErroLogisticaPDV, match="justificativa"):
        integracao.conciliar_contratacao_pdv(
            erro.value.operation_id,
            "pedido-pdv-123",
            "ADMIN",
            confirmado_por="operador",
            justificativa="",
            rastreador=Mock(),
            claim_token=erro.value.claim["owner_token"],
            claim_fencing_version=erro.value.claim["fencing_version"],
        )


def test_segundo_rascunho_nao_recupera_operacao_do_primeiro(banco):
    retorno = contratar(Mock(return_value=resultado_externo()), "draft-a")

    assert integracao.obter_estado_logistica_pdv("draft-b") is None
    estado = integracao.obter_estado_logistica_pdv("draft-a")
    assert estado["envio"]["id"] == retorno["envio_id"]
    assert estado["operacao"]["draft_operation_id"] == "draft-a"


def test_dois_rascunhos_simultaneos_mantem_operacoes_independentes(banco):
    primeiro = contratar(
        Mock(return_value={**resultado_externo(), "provider_shipment_id": "A"}),
        "draft-a",
    )
    segundo = contratar(
        Mock(return_value={**resultado_externo(), "provider_shipment_id": "B"}),
        "draft-b",
    )

    operacoes = listar_operacoes_logisticas(source_type="PDV")
    assert {item["draft_operation_id"] for item in operacoes} == {
        "draft-a",
        "draft-b",
    }
    assert primeiro["operation_id"] != segundo["operation_id"]


def test_claim_persistente_exclui_proprietarios_independentes(banco):
    retorno = contratar(
        Mock(return_value=resultado_externo()), "draft-claim"
    )
    primeiro = retorno["claim"]
    assert primeiro["fencing_version"] >= 1

    with pytest.raises(integracao.ErroLogisticaPDV, match="outra janela"):
        integracao.reivindicar_rascunho_persistente(
            "draft-claim", "owner-b"
        )

    outro = integracao.reivindicar_rascunho_persistente(
        "draft-independente", "owner-b"
    )
    assert outro["draft_operation_id"] == "draft-independente"


def test_claim_expirado_e_reivindicado_com_novo_fencing(banco):
    primeiro_retorno = contratar(
        Mock(return_value=resultado_externo()), "draft-expira"
    )
    primeiro = primeiro_retorno["claim"]
    with sqlite3.connect(banco) as conn:
        conn.execute(
            "UPDATE pdv_rascunho_claims SET expira_em = 0 "
            "WHERE draft_operation_id = 'draft-expira'"
        )
        conn.commit()

    segundo = integracao.reivindicar_rascunho_persistente(
        "draft-expira", "owner-novo"
    )
    assert segundo["fencing_version"] > primeiro["fencing_version"]
    with sqlite3.connect(banco) as conn:
        with pytest.raises(
            integracao.ErroLogisticaPDV, match="expirou|assumida"
        ):
            integracao.validar_claim_pdv(
                conn,
                "draft-expira",
                primeiro["owner_token"],
                primeiro["fencing_version"],
            )
    with pytest.raises(
        integracao.ErroLogisticaPDV, match="expirou|assumida"
    ):
        integracao.registrar_checkpoint_pdv(
            integracao.listar_operacoes_logisticas(
                source_type="PDV"
            )[0]["operation_id"],
            "CARRINHO_CRIADO",
            {"provider_operation_id": "pedido-antigo"},
            claim=primeiro,
        )


def test_operacao_incerta_nao_cria_nova_reserva_apos_expiracao(banco):
    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV) as erro:
        contratar(
            Mock(side_effect=ErroProvedor("timeout")),
            "draft-incerto",
        )
    with sqlite3.connect(banco) as conn:
        conn.execute(
            "UPDATE pdv_rascunho_claims SET expira_em = 0 "
            "WHERE draft_operation_id = 'draft-incerto'"
        )
    novo_claim = integracao.reivindicar_rascunho_persistente(
        "draft-incerto", "owner-recuperador"
    )
    assert novo_claim["fencing_version"] > erro.value.claim["fencing_version"]
    with pytest.raises(
        integracao.OperacaoPendenteConciliacaoPDV, match="pendente"
    ):
        integracao.contratar_frete_pdv(
            "ADMIN",
            cotacao(),
            volumes(),
            "07000-000",
            "12345-678",
            30,
            draft_operation_id="draft-incerto",
            draft_snapshot={"items": []},
            claim_owner_id="owner-recuperador",
            claim_token=novo_claim["owner_token"],
            claim_fencing_version=novo_claim["fencing_version"],
            destinatario_dados={
                "nome": "Cliente PDV",
                "telefone": "11999999999",
                "cep": "12345678",
                "rua": "Rua Teste",
                "numero": "10",
                "bairro": "Centro",
                "cidade": "São Paulo",
                "estado": "SP",
            },
            contratador=Mock(),
        )


def test_concorrencia_real_processos_takeover_e_liberacao_condicional(
    banco
):
    retorno = contratar(
        Mock(
            return_value={
                **resultado_externo(),
                "provider_shipment_id": "pedido-pdv-mp",
            }
        ),
        "draft-processos",
    )
    assert integracao.liberar_claim_pdv(
        "draft-processos",
        retorno["claim"]["owner_token"],
        retorno["claim"]["fencing_version"],
    )
    owner_antigo = "owner-antigo"
    status_primeiro, claim_antigo = _executar_processo_pdv(
        banco,
        "claim",
        "draft-processos",
        owner_antigo,
    )
    assert status_primeiro == "ok"
    status_segundo, detalhe_segundo = _executar_processo_pdv(
        banco,
        "claim",
        "draft-processos",
        "owner-concorrente",
    )
    assert status_segundo == "erro"
    assert "outra janela" in detalhe_segundo

    with sqlite3.connect(banco) as conn:
        conn.execute(
            "UPDATE pdv_rascunho_claims SET expira_em = 0 "
            "WHERE draft_operation_id = 'draft-processos'"
        )
        conn.commit()
    status_novo, claim_novo = _executar_processo_pdv(
        banco,
        "claim",
        "draft-processos",
        "owner-novo",
    )
    assert status_novo == "ok"
    assert claim_novo["fencing_version"] > claim_antigo["fencing_version"]

    status_antigo, liberou_antigo = _executar_processo_pdv(
        banco,
        "release",
        "draft-processos",
        "owner-processos",
        claim_antigo,
    )
    assert (status_antigo, liberou_antigo) == ("ok", False)

    status_stale, bloqueios = _executar_processo_pdv(
        banco,
        "stale",
        "draft-processos",
        "owner-stale",
        claim_antigo,
    )
    assert status_stale == "ok"
    assert bloqueios and all(bloqueios.values())

    status_release, liberado = _executar_processo_pdv(
        banco,
        "release",
        "draft-processos",
        "owner-novo",
        claim_novo,
    )
    assert (status_release, liberado) == ("ok", True)
    status_reclaim, reclaim = _executar_processo_pdv(
        banco,
        "claim",
        "draft-processos",
        "owner-final",
    )
    assert status_reclaim == "ok"
    assert reclaim["fencing_version"] > claim_novo["fencing_version"]

    with sqlite3.connect(banco) as conn:
        conn.execute(
            "UPDATE operacoes_logisticas "
            "SET state = 'PENDENTE_CONCILIACAO' "
            "WHERE draft_operation_id = 'draft-processos'"
        )
        conn.commit()
    status_incerto, resultado_incerto = _executar_processo_pdv(
        banco,
        "nova_contratacao",
        "draft-processos",
        "owner-final",
        reclaim,
    )
    assert (status_incerto, resultado_incerto) == (
        "ok",
        {"externo": False},
    )


def test_reinicio_reivindica_mesmo_rascunho_uma_unica_vez(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))

    integracao._RASCUNHOS_REIVINDICADOS.clear()
    with sqlite3.connect(banco) as conn:
        conn.execute(
            "UPDATE pdv_rascunho_claims SET expira_em = 0 "
            "WHERE draft_operation_id = 'draft-pdv-1'"
        )
        conn.commit()
    claim = integracao.reivindicar_rascunho_pdv_para_recuperacao(
        "owner-recuperado"
    )
    draft = claim["draft_operation_id"]
    assert draft == "draft-pdv-1"
    estado = integracao.obter_estado_logistica_pdv(draft)
    assert estado["envio"]["id"] == retorno["envio_id"]
    assert (
        integracao.reivindicar_rascunho_pdv_para_recuperacao(
            "owner-segundo"
        )
        is None
    )


def test_operacao_legada_sem_assinatura_nao_e_adotada_automaticamente(
    banco
):
    with sqlite3.connect(banco) as conn:
        conn.execute(
            "INSERT INTO operacoes_logisticas "
            "(operation_id, source_type, provider, state, payload_json, "
            "draft_operation_id, draft_context_hash) "
            "VALUES ('pdv-legado', 'PDV', 'superfrete', "
            "'PENDENTE_CONCILIACAO', '{}', 'draft-legado', '')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO configuracoes (chave, valor) "
            "VALUES (?, ?)",
            ("pdv_rascunhos_logistica_ativos", '["draft-legado"]'),
        )

    assert (
        integracao.reivindicar_rascunho_pdv_para_recuperacao(
            "owner-legado"
        )
        is None
    )


def venda_para_validar(retorno, modalidade="TRANSPORTADORA", draft="draft-pdv-1"):
    return {
        "operation_id": draft,
        "draft_operation_id": draft,
        "frete_modalidade": modalidade,
        "frete_operation_id": retorno["operation_id"],
        "frete_envio_id": retorno["envio_id"],
        "frete_context_hash": retorno["draft_context_hash"],
        "frete_contexto": retorno["payload"]["draft_context"],
        "frete": 30,
        "frete_claim_token": retorno["claim"]["owner_token"],
        "frete_claim_version": retorno["claim"]["fencing_version"],
        "items": [{"produto_id": 1, "nome": "Item", "quantidade": 1}],
        "cliente": "Cliente PDV",
        "orcamento_vinculado": {"cliente_id": 1},
    }


@pytest.mark.parametrize("modalidade", ["RETIRADA", "ENTREGA_PROPRIA"])
def test_finalizacao_bloqueia_modalidade_incompativel(
    banco, modalidade
):
    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV):
        contratar(Mock(side_effect=ErroProvedor("timeout")))
    with sqlite3.connect(banco) as conn:
        with pytest.raises(
            integracao.ErroLogisticaPDV, match="não pode ignorar"
        ):
            integracao.validar_finalizacao_pdv(
                conn,
                {
                    "operation_id": "draft-pdv-1",
                    "draft_operation_id": "draft-pdv-1",
                    "frete_modalidade": modalidade,
                    "frete_operation_id": "",
                    "frete_envio_id": None,
                },
            )


def test_finalizacao_transportadora_correspondente_e_aceita(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))
    with sqlite3.connect(banco) as conn:
        integracao.validar_finalizacao_pdv(
            conn, venda_para_validar(retorno)
        )


def test_finalizacao_rejeita_outro_rascunho_ou_contexto_alterado(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))
    venda = venda_para_validar(retorno)
    with sqlite3.connect(banco) as conn:
        outro = {**venda, "operation_id": "draft-outro", "draft_operation_id": "draft-outro"}
        with pytest.raises(integracao.ErroLogisticaPDV, match="não foi encontrada"):
            integracao.validar_finalizacao_pdv(conn, outro)
        alterada = dict(venda)
        alterada["frete_contexto"] = {
            **venda["frete_contexto"],
            "destinatario": {"name": "Outro", "postal_code": "99999999"},
        }
        with pytest.raises(integracao.ErroLogisticaPDV, match="alterados"):
            integracao.validar_finalizacao_pdv(conn, alterada)


def test_finalizacao_rejeita_conteudo_comercial_alterado(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))
    venda = venda_para_validar(retorno)
    venda["items"] = [
        {"produto_id": 2, "nome": "Outro item", "quantidade": 4}
    ]
    with sqlite3.connect(banco) as conn:
        with pytest.raises(integracao.ErroLogisticaPDV, match="produtos"):
            integracao.validar_finalizacao_pdv(conn, venda)


def test_finalizacao_rejeita_cliente_venda_alterado(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))
    venda = venda_para_validar(retorno)
    venda["orcamento_vinculado"] = {
        "cliente_id": 999,
        "cliente": "Outro Cliente",
    }
    with sqlite3.connect(banco) as conn:
        with pytest.raises(
            integracao.ErroLogisticaPDV, match="cliente vinculado"
        ):
            integracao.validar_finalizacao_pdv(conn, venda)


def test_contratacao_preserva_comprador_e_destinatario_diferentes(banco):
    retorno = integracao.contratar_frete_pdv(
        "ADMIN",
        cotacao(),
        volumes(),
        "07000-000",
        "12345-678",
        30,
        cliente="Comprador",
        draft_operation_id="draft-terceiro",
        draft_snapshot={
            "items": [{"produto_id": 1, "nome": "Item", "quantidade": 1}]
        },
        claim_owner_id="owner-terceiro",
        cliente_id=7,
        destinatario_dados={
            "cliente_id": None,
            "nome": "Destinatário Terceiro",
            "telefone": "11999999999",
            "cep": "12345678",
            "rua": "Rua de Entrega",
            "numero": "99",
            "bairro": "Bairro",
            "cidade": "Cidade",
            "estado": "SP",
        },
        contratador=Mock(return_value=resultado_externo()),
    )
    payload = retorno["payload"]
    assert payload["cliente_venda"]["id"] == 7
    assert payload["cliente_venda"]["nome"] == "Comprador"
    assert payload["destinatario"]["nome"] == "Destinatário Terceiro"
    assert payload["destinatario"]["cliente_id"] == ""


def test_contratacao_bloqueia_destinatario_incompleto_sem_http(banco):
    externo = Mock()
    with pytest.raises(
        integracao.ErroLogisticaPDV, match="destinatário"
    ):
        integracao.contratar_frete_pdv(
            "ADMIN",
            cotacao(),
            volumes(),
            "07000-000",
            "12345-678",
            30,
            draft_operation_id="draft-incompleto",
            draft_snapshot={"items": []},
            claim_owner_id="owner-incompleto",
            cliente_id=1,
            destinatario_dados={"nome": "Sem Endereço"},
            contratador=externo,
        )
    externo.assert_not_called()
    assert listar_operacoes_logisticas(source_type="PDV") == []


def test_finalizacao_nao_inclui_pagamentos_no_conteudo_logistico(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))
    venda = venda_para_validar(retorno)
    venda["payments"] = [
        {"metodo": "PIX", "valor": 15},
        {"metodo": "CARTAO", "valor": 115},
    ]
    with sqlite3.connect(banco) as conn:
        integracao.validar_finalizacao_pdv(conn, venda)


@pytest.mark.parametrize("novo_valor", [20, 40])
def test_ajuste_valor_frete_atualiza_contexto_e_preserva_custo(
    banco, novo_valor
):
    retorno = contratar(Mock(return_value=resultado_externo()))
    atualizado = integracao.atualizar_valor_frete_pdv(
        retorno["operation_id"],
        novo_valor,
        claim_token=retorno["claim"]["owner_token"],
        claim_fencing_version=retorno["claim"]["fencing_version"],
    )
    assert atualizado["valor"] == novo_valor
    assert atualizado["custo_preservado"] == 25.5
    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    payload = json.loads(operacao["payload_json"])
    assert payload["valor_cobrado_cliente"] == novo_valor
    assert operacao["draft_context_hash"] == atualizado["hash"]
    envio = listar_envios(source_type="PDV")[0]
    assert envio["valor_cobrado_cliente"] == novo_valor
    assert envio["custo_real_transportadora"] == 25.5


def test_ajuste_valor_frete_falha_rollback(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))
    hash_original = retorno["draft_context_hash"]
    with sqlite3.connect(banco) as conn:
        conn.execute(
            """
            CREATE TRIGGER impedir_ajuste_frete
            BEFORE UPDATE OF valor_frete ON envios
            BEGIN SELECT RAISE(ABORT, 'bloqueio de teste'); END
            """
        )
    with pytest.raises(sqlite3.DatabaseError, match="bloqueio de teste"):
        integracao.atualizar_valor_frete_pdv(
            retorno["operation_id"],
            40,
            claim_token=retorno["claim"]["owner_token"],
            claim_fencing_version=retorno["claim"]["fencing_version"],
        )
    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    envio = listar_envios(source_type="PDV")[0]
    assert operacao["draft_context_hash"] == hash_original
    assert envio["valor_cobrado_cliente"] == 30
    assert envio["custo_real_transportadora"] == 25.5


def test_finalizacao_rejeita_divergencia_valor_frete(banco):
    retorno = contratar(Mock(return_value=resultado_externo()))
    venda = venda_para_validar(retorno)
    venda["frete"] = 29.0
    with sqlite3.connect(banco) as conn:
        with pytest.raises(integracao.ErroLogisticaPDV, match="diverge"):
            integracao.validar_finalizacao_pdv(conn, venda)


@pytest.mark.parametrize(
    "resposta,mensagem",
    [
        ({}, "estruturada"),
        (
            {"provider": "superfrete", "status": "CONTRATADO"},
            "não identificou",
        ),
        (
            {
                "provider": "superfrete",
                "provider_shipment_id": "outro-id",
                "status": "CONTRATADO",
            },
            "diverge",
        ),
        (
            {
                "provider": "superfrete",
                "provider_shipment_id": "pedido-pdv-123",
                "status": "DESCONHECIDO",
            },
            "status reconhecido",
        ),
    ],
)
def test_conciliacao_rejeita_resposta_sem_evidencia_positiva(
    banco, resposta, mensagem
):
    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV) as erro:
        contratar(Mock(side_effect=ErroProvedor("timeout")))

    with pytest.raises(integracao.ErroLogisticaPDV, match=mensagem):
        integracao.conciliar_contratacao_pdv(
            erro.value.operation_id,
            "pedido-pdv-123",
            "ADMIN",
            confirmado_por="operador",
            justificativa="painel conferido",
            rastreador=Mock(return_value=resposta),
            claim_token=erro.value.claim["owner_token"],
            claim_fencing_version=erro.value.claim["fencing_version"],
        )
    assert listar_envios(source_type="PDV") == []
    assert (
        listar_operacoes_logisticas(source_type="PDV")[0]["state"]
        == OPERACAO_PENDENTE_CONCILIACAO
    )


def test_checkpoint_preserva_order_id_antes_de_timeout(banco):
    def contratador(envio):
        checkpoint = envio["_registrar_checkpoint"]
        checkpoint(
            "CARRINHO_CRIADO",
            {"provider_operation_id": "pedido-checkpoint"},
        )
        checkpoint(
            "CHECKOUT_INICIADO",
            {"provider_operation_id": "pedido-checkpoint"},
        )
        raise ErroProvedor(
            "timeout checkout",
            payload={"provider_operation_id": "pedido-checkpoint"},
        )

    with pytest.raises(integracao.OperacaoPendenteConciliacaoPDV):
        contratar(contratador)

    operacao = listar_operacoes_logisticas(source_type="PDV")[0]
    payload = json.loads(operacao["payload_json"])
    assert operacao["provider_operation_id"] == "pedido-checkpoint"
    assert operacao["state"] == OPERACAO_PENDENTE_CONCILIACAO
    assert "CARRINHO_CRIADO" in payload["checkpoints"]
    assert "CHECKOUT_INICIADO" in payload["checkpoints"]


def test_migracao_adiciona_identidade_de_rascunho_sem_apagar_legado(
    monkeypatch, tmp_path
):
    caminho = tmp_path / "legado.db"
    with sqlite3.connect(caminho) as conn:
        conn.executescript(
            """
            CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT);
            CREATE TABLE envios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                os_id INTEGER,
                provider TEXT DEFAULT '',
                provider_shipment_id TEXT
            );
            CREATE TABLE operacoes_logisticas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_id TEXT NOT NULL UNIQUE,
                source_type TEXT,
                source_id INTEGER,
                provider TEXT,
                state TEXT,
                payload_json TEXT
            );
            INSERT INTO operacoes_logisticas
                (operation_id, source_type, state, payload_json)
            VALUES ('legado-1', 'PDV', 'PENDENTE_CONCILIACAO', '{}');
            """
        )
    monkeypatch.setattr(
        config, "get_db_connection", lambda: sqlite3.connect(caminho)
    )
    garantir_estrutura_logistica()

    with sqlite3.connect(caminho) as conn:
        colunas_op = {
            row[1] for row in conn.execute(
                "PRAGMA table_info(operacoes_logisticas)"
            ).fetchall()
        }
        colunas_envio = {
            row[1]
            for row in conn.execute(
                "PRAGMA table_info(envios)"
            ).fetchall()
        }
        legado = conn.execute(
            "SELECT operation_id, state FROM operacoes_logisticas"
        ).fetchone()
    assert {"draft_operation_id", "draft_context_hash"} <= colunas_op
    assert {"draft_operation_id", "draft_context_hash"} <= colunas_envio
    assert legado == ("legado-1", "PENDENTE_CONCILIACAO")
