# -*- coding: utf-8 -*-
"""F6 Logistica: cancelamento externo SuperFrete/Melhor Envio.

Endpoints oficiais documentados (nenhum inventado):
- SuperFrete: POST /api/v0/order/cancel
  {"order": {"id", "description"}} -> 200 {"<id>": {"canceled": true}};
  409 quando postado/entregue/cancelado.
- Melhor Envio: POST /api/v2/me/shipment/cancellable {"orders": [id]} e
  POST /api/v2/me/shipment/cancel
  {"order": {"id", "reason_id": "2", "description"}} -> 200 mesmo mapa.

Mocks apenas: nenhuma chamada real, nenhuma credencial real. Uma falha
externa nunca produz sucesso local.
"""

import io
import json
import os
import sys
import unittest
import urllib.error
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import core.logistica.os_integration as os_int  # noqa: E402
from core.logistica import ui as ui_mod  # noqa: E402
from core.logistica.providers.base import ErroProvedor, ErroProvedorLocal  # noqa: E402
from core.logistica.providers.correios import CorreiosProvedor  # noqa: E402
from core.logistica.providers.melhor_envio import MelhorEnvioProvedor  # noqa: E402
from core.logistica.providers.superfrete import SuperFreteProvedor  # noqa: E402
from core.logistica.ui import FrmLogistica, envio_pode_cancelar  # noqa: E402

URL_SF = "https://sandbox.superfrete.com/api/v0/order/cancel"
URL_ME_CANCEL = "https://sandbox.melhorenvio.com.br/api/v2/me/shipment/cancel"
URL_ME_CANCELLABLE = (
    "https://sandbox.melhorenvio.com.br/api/v2/me/shipment/cancellable"
)
MOTIVO = "Cliente desistiu da compra"


class FakeResp:
    def __init__(self, corpo):
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo).encode()
        elif isinstance(corpo, str):
            corpo = corpo.encode()
        self._corpo = corpo
        self.status = 200
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(url, codigo):
    return urllib.error.HTTPError(
        url, codigo, "erro", hdrs=Message(), fp=io.BytesIO(b"{}")
    )


def _envio_cancelar(**extra):
    envio = {
        "provider_shipment_id": "ord-1",
        "motivo_cancelamento": MOTIVO,
    }
    envio.update(extra)
    return envio


class _Captura:
    def __init__(self, efeitos):
        self.efeitos = list(efeitos)
        self.requisicoes = []

    def __call__(self, req, timeout=None):
        self.requisicoes.append(req)
        efeito = self.efeitos.pop(0)
        if isinstance(efeito, BaseException):
            raise efeito
        return FakeResp(efeito) if not isinstance(efeito, FakeResp) else efeito


class TestAdapterSuperFrete(unittest.TestCase):
    def _cancelar(self, efeitos, envio=None, token="tok-sf-a"):
        captura = _Captura(efeitos)
        prov = SuperFreteProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.superfrete.GerenciadorOAuth"
        ) as mock_oauth, patch(
            "urllib.request.urlopen", captura
        ):
            mock_oauth.return_value.obter_token_acesso.return_value = token
            return prov.cancelar(envio or _envio_cancelar()), captura, mock_oauth

    def test_cancelamento_confirmado(self):
        resultado, captura, mock_oauth = self._cancelar(
            [{"ord-1": {"canceled": True}}]
        )
        self.assertEqual(resultado["status"], "CANCELADO")
        self.assertTrue(resultado["canceled"])
        mock_oauth.return_value.obter_token_acesso.assert_called_once_with(
            "oficina-a", "superfrete"
        )
        self.assertEqual(len(captura.requisicoes), 1)
        req = captura.requisicoes[0]
        self.assertTrue(req.full_url.endswith("/api/v0/order/cancel"))
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Authorization"), "Bearer tok-sf-a")
        corpo = json.loads(req.data.decode())
        self.assertEqual(corpo, {"order": {"id": "ord-1", "description": MOTIVO}})

    def test_http_409_nao_cancelavel(self):
        with self.assertRaises(ErroProvedor) as cm:
            self._cancelar([http_error(URL_SF, 409)])
        self.assertEqual(cm.exception.status, 409)

    def test_http_401_marca_conexao_invalida(self):
        captura = _Captura([http_error(URL_SF, 401)])
        prov = SuperFreteProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.superfrete.GerenciadorOAuth"
        ) as mock_sf, patch(
            "infra.central_oauth.GerenciadorOAuth"
        ) as mock_central, patch(
            "urllib.request.urlopen", captura
        ):
            mock_sf.return_value.obter_token_acesso.return_value = "tok-sf-a"
            mock_central.return_value.marcar_invalida.return_value = True
            with self.assertRaises(ErroProvedor) as cm:
                prov.cancelar(_envio_cancelar())
        self.assertEqual(cm.exception.status, 401)
        self.assertNotIn("tok-sf-a", str(cm.exception))
        mock_central.return_value.marcar_invalida.assert_called_once_with(
            "oficina-a", "superfrete"
        )
        self.assertEqual(len(captura.requisicoes), 1)

    def test_http_403_404_429_500_503_sem_retry(self):
        for codigo in (403, 404, 429, 500, 503):
            with self.subTest(codigo=codigo):
                captura = _Captura([http_error(URL_SF, codigo)])
                prov = SuperFreteProvedor(oficina_id="oficina-a")
                with patch(
                    "core.logistica.providers.base.exigir_licenca_logistica",
                    lambda: None,
                ), patch(
                    "core.logistica.providers.superfrete.GerenciadorOAuth"
                ) as mock_oauth, patch(
                    "urllib.request.urlopen", captura
                ), patch(
                    "core.logistica.providers.http._dormir"
                ) as dormir:
                    mock_oauth.return_value.obter_token_acesso.return_value = "tok"
                    with self.assertRaises(ErroProvedor) as cm:
                        prov.cancelar(_envio_cancelar())
                self.assertEqual(cm.exception.status, codigo)
                self.assertEqual(len(captura.requisicoes), 1)
                dormir.assert_not_called()

    def test_timeout_antes_da_resposta_sem_retry(self):
        captura = _Captura([TimeoutError("timeout")])
        prov = SuperFreteProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.superfrete.GerenciadorOAuth"
        ) as mock_oauth, patch("urllib.request.urlopen", captura):
            mock_oauth.return_value.obter_token_acesso.return_value = "tok"
            with self.assertRaises(ErroProvedor) as cm:
                prov.cancelar(_envio_cancelar())
        self.assertIsNone(cm.exception.status)
        self.assertEqual(len(captura.requisicoes), 1)

    def test_resposta_200_nao_confirmada(self):
        with self.assertRaises(ErroProvedor) as cm:
            self._cancelar([{"ord-1": {"canceled": False}}])
        self.assertEqual(cm.exception.payload["codigo"], "NAO_CONFIRMADO")

    def test_sem_motivo_nao_chama_provedor(self):
        captura = _Captura([])
        prov = SuperFreteProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch("urllib.request.urlopen", captura):
            with self.assertRaises(ErroProvedorLocal):
                prov.cancelar({"provider_shipment_id": "ord-1"})
        self.assertEqual(captura.requisicoes, [])

    def test_sem_credencial_nao_chama_provedor(self):
        captura = _Captura([])
        prov = SuperFreteProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.superfrete.GerenciadorOAuth"
        ) as mock_oauth, patch(
            "urllib.request.urlopen", captura
        ):
            mock_oauth.return_value.obter_token_acesso.return_value = None
            with self.assertRaises(ErroProvedorLocal):
                prov.cancelar(_envio_cancelar())
        self.assertEqual(captura.requisicoes, [])


class TestAdapterMelhorEnvio(unittest.TestCase):
    def _cancelar(self, efeitos, envio=None):
        captura = _Captura(efeitos)
        prov = MelhorEnvioProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.melhor_envio.GerenciadorOAuth"
        ) as mock_oauth, patch(
            "urllib.request.urlopen", captura
        ):
            mock_oauth.return_value.obter_token_acesso.return_value = "tok-me-a"
            return prov.cancelar(envio or _envio_cancelar()), captura, mock_oauth

    def test_cancelamento_confirmado(self):
        resultado, captura, mock_oauth = self._cancelar(
            [
                {"ord-1": {"cancellable": True, "time": 0}},
                {"ord-1": {"canceled": True}},
            ]
        )
        self.assertEqual(resultado["status"], "CANCELADO")
        self.assertTrue(resultado["canceled"])
        mock_oauth.return_value.obter_token_acesso.assert_called_with(
            "oficina-a", "melhor_envio"
        )
        self.assertEqual(len(captura.requisicoes), 2)
        self.assertTrue(
            captura.requisicoes[0].full_url.endswith("/shipment/cancellable")
        )
        self.assertEqual(
            json.loads(captura.requisicoes[0].data.decode()),
            {"orders": ["ord-1"]},
        )
        req = captura.requisicoes[1]
        self.assertTrue(req.full_url.endswith("/shipment/cancel"))
        self.assertEqual(req.get_header("Authorization"), "Bearer tok-me-a")
        self.assertEqual(
            json.loads(req.data.decode()),
            {
                "order": {
                    "id": "ord-1",
                    "reason_id": "2",
                    "description": MOTIVO,
                }
            },
        )

    def test_nao_cancelavel_nao_envia_cancelamento(self):
        captura = _Captura([{"ord-1": {"cancellable": False, "time": 0}}])
        prov = MelhorEnvioProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.melhor_envio.GerenciadorOAuth"
        ) as mock_oauth, patch("urllib.request.urlopen", captura):
            mock_oauth.return_value.obter_token_acesso.return_value = "tok"
            with self.assertRaises(ErroProvedorLocal) as cm:
                prov.cancelar(_envio_cancelar())
        self.assertEqual(cm.exception.payload["codigo"], "NAO_CANCELAVEL")
        self.assertEqual(len(captura.requisicoes), 1)  # so a verificacao

    def test_http_403_no_cancelamento_sem_retry(self):
        captura = _Captura(
            [
                {"ord-1": {"cancellable": True, "time": 0}},
                http_error(URL_ME_CANCEL, 403),
            ]
        )
        prov = MelhorEnvioProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.melhor_envio.GerenciadorOAuth"
        ) as mock_oauth, patch("urllib.request.urlopen", captura):
            mock_oauth.return_value.obter_token_acesso.return_value = "tok"
            with self.assertRaises(ErroProvedor) as cm:
                prov.cancelar(_envio_cancelar())
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(len(captura.requisicoes), 2)

    def test_timeout_no_cancelamento_sem_retry_do_post(self):
        captura = _Captura(
            [{"ord-1": {"cancellable": True, "time": 0}}, TimeoutError("timeout")]
        )
        prov = MelhorEnvioProvedor(oficina_id="oficina-a")
        with patch(
            "core.logistica.providers.base.exigir_licenca_logistica", lambda: None
        ), patch(
            "core.logistica.providers.melhor_envio.GerenciadorOAuth"
        ) as mock_oauth, patch("urllib.request.urlopen", captura):
            mock_oauth.return_value.obter_token_acesso.return_value = "tok"
            with self.assertRaises(ErroProvedor):
                prov.cancelar(_envio_cancelar())
        self.assertEqual(len(captura.requisicoes), 2)  # cancel POST 1x so

    def test_correios_sem_suporte_externo(self):
        with self.assertRaises(ErroProvedorLocal):
            CorreiosProvedor().cancelar({"provider_shipment_id": "x"})


def _envio_os(**extra):
    envio = {
        "id": 55,
        "os_id": 701,
        "provider": "superfrete",
        "provider_shipment_id": "ord-1",
        "status_envio": "CONTRATADO",
        "codigo_rastreio": "BR1",
        "tracking_url": "https://rastreio/BR1",
        "label_url": "https://provedor/etiqueta.pdf",
        "valor_cobrado_cliente": 30.0,
        "valor_cotado": 25.0,
        "custo_real_transportadora": 25.0,
        "resultado_frete": 5.0,
        "cancelado_em": "",
        "operation_id": "op-1",
        "payload_json": json.dumps(
            {
                "operation_id": "op-1",
                "resultado": {"provider_shipment_id": "ord-1"},
                "cotacao": {"provider": "superfrete", "valor_cotado": 25.0},
            }
        ),
    }
    envio.update(extra)
    return envio


class TestOrquestracaoOS(unittest.TestCase):
    def _chamar(self, envio, cancelador=None, consultor=None, oficina_id="oficina-a"):
        chamadas = {"status": [], "envio": [], "eventos": [], "operacao": []}
        dados = {"os": {"id": 701, "status": "ABERTA"}, "envios": [envio]}
        with patch.object(
            os_int, "validar_acesso_logistica_os", lambda role: None
        ), patch.object(
            os_int, "garantir_estrutura_logistica", lambda: None
        ), patch.object(
            os_int, "_validar_os_definitiva", return_value=(701, dados)
        ), patch.object(
            os_int,
            "atualizar_status_envio",
            lambda *a, **k: chamadas["status"].append((a, k)),
        ), patch.object(
            os_int,
            "atualizar_envio",
            lambda *a, **k: chamadas["envio"].append((a, k)),
        ), patch.object(
            os_int,
            "registrar_evento",
            lambda *a, **k: chamadas["eventos"].append((a, k)) or True,
        ), patch.object(
            os_int,
            "obter_operacao_logistica",
            return_value={"state": "VINCULADO"},
        ), patch.object(
            os_int,
            "avancar_operacao_logistica",
            lambda *a, **k: chamadas["operacao"].append((a, k)),
        ), patch.object(
            os_int, "resolver_oficina_id", return_value="oficina-resolvida"
        ):
            resultado = os_int.cancelar_envio_os(
                701,
                "operador",
                55,
                motivo=MOTIVO,
                oficina_id=oficina_id,
                cancelador=cancelador,
                consultor=consultor,
            )
        return resultado, chamadas

    @staticmethod
    def _evidencia(chamadas, indice=0):
        args, kwargs = (
            chamadas["status"][indice]
            if chamadas["status"]
            else chamadas["envio"][indice]
        )
        dados = kwargs or (args[1] if len(args) > 1 else {})
        return json.loads(dados["payload_json"])

    def test_confirmado_preserva_financeiro_etiqueta_e_historico(self):
        recebidos = []

        def cancelador(envio):
            recebidos.append(dict(envio))
            return {
                "provider": envio["provider"],
                "provider_shipment_id": "ord-1",
                "status": "CANCELADO",
                "canceled": True,
                "cancelado_em": "2026-12-14T00:00:00+00:00",
            }

        resultado, chamadas = self._chamar(_envio_os(), cancelador=cancelador)
        self.assertEqual(resultado["cancelamento_estado"], "CONFIRMADO")
        self.assertTrue(resultado["cancelamento_confirmado"])
        self.assertEqual(resultado["status_envio"], "CANCELADO")
        self.assertEqual(resultado["reembolso_estado"], "NAO_INFORMADO")
        self.assertEqual(recebidos[0]["oficina_id"], "oficina-a")
        self.assertEqual(recebidos[0]["motivo_cancelamento"], MOTIVO)
        self.assertEqual(len(chamadas["status"]), 1)
        _args, kwargs = chamadas["status"][0]
        # Somente status/cancelado_em/evidencia: financeiro e etiqueta intactos.
        self.assertEqual(set(kwargs), {"cancelado_em", "payload_json"})
        payload = json.loads(kwargs["payload_json"])
        self.assertEqual(payload["resultado"], {"provider_shipment_id": "ord-1"})
        self.assertEqual(payload["cancelamento"]["estado"], "CONFIRMADO")
        self.assertEqual(payload["cancelamento_historico"][-1]["estado"], "CONFIRMADO")
        self.assertEqual(chamadas["envio"], [])
        self.assertEqual(chamadas["operacao"][0][0][1], "CANCELADO")

    def test_confirmado_melhor_envio(self):
        resultado, chamadas = self._chamar(
            _envio_os(provider="melhor_envio"),
            cancelador=lambda e: {
                "status": "CANCELADO",
                "canceled": True,
                "cancelado_em": "2026-12-14T00:00:00+00:00",
            },
        )
        self.assertEqual(resultado["cancelamento_estado"], "CONFIRMADO")
        self.assertEqual(len(chamadas["status"]), 1)

    def test_ja_cancelada_sem_chamada_externa(self):
        cancelador = Mock(side_effect=AssertionError("nao deveria chamar"))
        resultado, chamadas = self._chamar(
            _envio_os(status_envio="CANCELADO", cancelado_em="2026-01-01 00:00:00"),
            cancelador=cancelador,
        )
        self.assertEqual(resultado["cancelamento_estado"], "JA_CANCELADO")
        cancelador.assert_not_called()
        self.assertEqual(chamadas["status"], [])
        self.assertEqual(chamadas["envio"], [])

    def test_timeout_e_429_geram_pendencia_sem_falso_sucesso(self):
        for exc in (
            ErroProvedor("Falha de rede com o provedor: timeout"),
            ErroProvedor("muitas requisicoes", status=429),
            ErroProvedor("falha", status=500),
            ErroProvedor("falha", status=503),
        ):
            with self.subTest(exc=exc, status=exc.status):
                chamadas_cancelador = []

                def cancelador(envio, exc=exc):
                    chamadas_cancelador.append(envio)
                    raise exc

                resultado, chamadas = self._chamar(
                    _envio_os(), cancelador=cancelador
                )
                self.assertEqual(
                    resultado["cancelamento_estado"], "PENDENTE_CONCILIACAO"
                )
                self.assertFalse(resultado["cancelamento_confirmado"])
                self.assertEqual(resultado["status_envio"], "CONTRATADO")
                self.assertEqual(len(chamadas_cancelador), 1)
                self.assertEqual(chamadas["status"], [])
                self.assertEqual(
                    self._evidencia(chamadas)["cancelamento"]["estado"],
                    "PENDENTE_CONCILIACAO",
                )

    def test_http_401_403_404_nao_confirmam(self):
        esperado = {401: "RECUSADO", 403: "NAO_PERMITIDO", 404: "RECUSADO"}
        for codigo, estado in esperado.items():
            with self.subTest(codigo=codigo):
                def cancelador(envio, codigo=codigo):
                    raise ErroProvedor("erro", status=codigo)

                resultado, chamadas = self._chamar(
                    _envio_os(), cancelador=cancelador
                )
                self.assertEqual(resultado["cancelamento_estado"], estado)
                self.assertFalse(resultado["cancelamento_confirmado"])
                self.assertEqual(chamadas["status"], [])

    def test_nao_cancelavel_e_recusa_local(self):
        def cancelador(envio):
            raise ErroProvedorLocal(
                "nao cancelavel", payload={"codigo": "NAO_CANCELAVEL"}
            )

        resultado, chamadas = self._chamar(_envio_os(), cancelador=cancelador)
        self.assertEqual(resultado["cancelamento_estado"], "NAO_PERMITIDO")
        self.assertEqual(chamadas["status"], [])

    def test_resposta_nao_confirmada_nao_cancela_local(self):
        resultado, chamadas = self._chamar(
            _envio_os(),
            cancelador=lambda e: {"status": "CONTRATADO", "canceled": False},
        )
        self.assertEqual(resultado["cancelamento_estado"], "RECUSADO")
        self.assertEqual(chamadas["status"], [])

    def test_409_consulta_confirma_ou_recusa(self):
        def cancelador(envio):
            raise ErroProvedor("Esse pedido nao pode mais ser cancelado!", status=409)

        resultado, chamadas = self._chamar(
            _envio_os(),
            cancelador=cancelador,
            consultor=lambda e: {"status": "CANCELED"},
        )
        self.assertEqual(resultado["cancelamento_estado"], "CONFIRMADO")
        self.assertEqual(len(chamadas["status"]), 1)

        resultado, chamadas = self._chamar(
            _envio_os(),
            cancelador=cancelador,
            consultor=lambda e: {"status": "RELEASED"},
        )
        self.assertEqual(resultado["cancelamento_estado"], "NAO_PERMITIDO")
        self.assertEqual(chamadas["status"], [])

    def test_pendente_anterior_concilia_sem_novo_post(self):
        payload = json.loads(_envio_os()["payload_json"])
        payload["cancelamento"] = {"estado": "PENDENTE_CONCILIACAO"}
        envio = _envio_os(payload_json=json.dumps(payload))
        cancelador = Mock(side_effect=AssertionError("POST nao deveria repetir"))
        consulta_oficinas = []

        def consultor(consulta):
            consulta_oficinas.append(consulta["oficina_id"])
            return {"status": "CANCELED"}

        resultado, chamadas = self._chamar(
            envio, cancelador=cancelador, consultor=consultor
        )
        self.assertEqual(resultado["cancelamento_estado"], "CONFIRMADO")
        cancelador.assert_not_called()
        self.assertEqual(consulta_oficinas, ["oficina-a"])
        self.assertEqual(len(chamadas["status"]), 1)

    def test_pendente_anterior_consulta_ativa_nao_confirma(self):
        payload = json.loads(_envio_os()["payload_json"])
        payload["cancelamento"] = {"estado": "PENDENTE_CONCILIACAO"}
        envio = _envio_os(payload_json=json.dumps(payload))
        cancelador = Mock(side_effect=AssertionError("POST nao deveria repetir"))
        resultado, chamadas = self._chamar(
            envio,
            cancelador=cancelador,
            consultor=lambda e: {"status": "RELEASED"},
        )
        self.assertEqual(resultado["cancelamento_estado"], "NAO_CONFIRMADO")
        cancelador.assert_not_called()
        self.assertEqual(chamadas["status"], [])

    def test_pendente_anterior_consulta_falha_mantem_pendencia(self):
        payload = json.loads(_envio_os()["payload_json"])
        payload["cancelamento"] = {"estado": "PENDENTE_CONCILIACAO"}
        envio = _envio_os(payload_json=json.dumps(payload))
        cancelador = Mock(side_effect=AssertionError("POST nao deveria repetir"))

        def consultor(consulta):
            raise ErroProvedor("Falha de rede com o provedor: timeout")

        resultado, chamadas = self._chamar(
            envio, cancelador=cancelador, consultor=consultor
        )
        self.assertEqual(resultado["cancelamento_estado"], "PENDENTE_CONCILIACAO")
        cancelador.assert_not_called()
        self.assertEqual(chamadas["status"], [])

    def test_provedor_sem_suporte_erro_local(self):
        cancelador = Mock()
        dados_envio = _envio_os(provider="correios")
        with patch.object(os_int, "validar_acesso_logistica_os", lambda r: None), \
            patch.object(os_int, "garantir_estrutura_logistica", lambda: None), \
            patch.object(
                os_int,
                "_validar_os_definitiva",
                return_value=(701, {"os": {"id": 701}, "envios": [dados_envio]}),
            ):
            with self.assertRaises(os_int.ErroLogisticaOS):
                os_int.cancelar_envio_os(
                    701, "operador", 55, motivo=MOTIVO, cancelador=cancelador
                )
        cancelador.assert_not_called()

    def test_isolamento_oficina_id_repassado(self):
        vistos = []

        def cancelador(envio):
            vistos.append(envio["oficina_id"])
            return {"status": "CANCELADO", "canceled": True}

        for oficina in ("oficina-a", "oficina-b"):
            resultado, _ = self._chamar(
                _envio_os(), cancelador=cancelador, oficina_id=oficina
            )
            self.assertEqual(resultado["cancelamento_estado"], "CONFIRMADO")
        self.assertEqual(vistos, ["oficina-a", "oficina-b"])


class TestInterfaceCancelamento(unittest.TestCase):
    def test_elegibilidade(self):
        self.assertTrue(envio_pode_cancelar(_envio_os()))
        self.assertFalse(
            envio_pode_cancelar(_envio_os(status_envio="POSTADO"))
        )
        self.assertFalse(
            envio_pode_cancelar(_envio_os(status_envio="CANCELADO"))
        )
        self.assertFalse(envio_pode_cancelar(_envio_os(provider="correios")))
        self.assertFalse(
            envio_pode_cancelar(_envio_os(provider_shipment_id=""))
        )

    def _instancia(self, envio):
        inst = object.__new__(FrmLogistica)
        inst.master = SimpleNamespace(role="ADMIN", _oficina_id="oficina-real-1")
        inst._os_resultado = {"os": {"id": 701}, "envios": [envio]}
        inst._ultimo_envio = None
        inst._cotacao_selecionada = None
        inst.lbl_mensagem = Mock()
        inst.btn_cancelar = Mock()
        return inst

    def _mensagem(self, inst):
        chamadas = inst.lbl_mensagem.configure.call_args_list
        return str(chamadas[-1].kwargs.get("text", "")) if chamadas else ""

    def test_acao_confirmada_atualiza_estado_local(self):
        inst = self._instancia(_envio_os())
        with patch.object(
            ui_mod, "pode_abrir_interface_logistica", return_value=True
        ), patch.object(ui_mod, "messagebox") as mb, patch.object(
            ui_mod,
            "cancelar_envio_os",
            return_value={
                "cancelamento_estado": "CONFIRMADO",
                "status_envio": "CANCELADO",
                "detalhe": "",
            },
        ) as cancelar:
            mb.askyesno.return_value = True
            inst._acao_cancelar_envio()
        cancelar.assert_called_once()
        self.assertEqual(cancelar.call_args.kwargs["oficina_id"], "oficina-real-1")
        self.assertTrue(cancelar.call_args.kwargs["motivo"])
        self.assertEqual(inst._os_resultado["envios"][0]["status_envio"], "CANCELADO")
        self.assertIn("confirmado", self._mensagem(inst).lower())

    def test_acao_pendente_nao_vira_sucesso(self):
        inst = self._instancia(_envio_os())
        with patch.object(
            ui_mod, "pode_abrir_interface_logistica", return_value=True
        ), patch.object(ui_mod, "messagebox") as mb, patch.object(
            ui_mod,
            "cancelar_envio_os",
            return_value={
                "cancelamento_estado": "PENDENTE_CONCILIACAO",
                "status_envio": "CONTRATADO",
                "detalhe": "",
            },
        ):
            mb.askyesno.return_value = True
            inst._acao_cancelar_envio()
        self.assertEqual(inst._os_resultado["envios"][0]["status_envio"], "CONTRATADO")
        self.assertIn("pendente", self._mensagem(inst).lower())

    def test_acao_recusada_pelo_usuario_nao_chama_provedor(self):
        inst = self._instancia(_envio_os())
        with patch.object(
            ui_mod, "pode_abrir_interface_logistica", return_value=True
        ), patch.object(ui_mod, "messagebox") as mb, patch.object(
            ui_mod, "cancelar_envio_os"
        ) as cancelar:
            mb.askyesno.return_value = False
            inst._acao_cancelar_envio()
        cancelar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
