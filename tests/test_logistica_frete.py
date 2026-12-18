# -*- coding: utf-8 -*-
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

config.CAMINHO_LOG = os.path.join(tempfile.mkdtemp(prefix="frete_test_"), "teste.log")

from core.logistica.credentials import obter_token
from core.logistica.frete import calcular_resultado, cotar_fretes, persistir_envio
from core.logistica.migration import garantir_estrutura_logistica
from core.logistica.repository import criar_envio, obter_envio
from core.logistica.providers.superfrete import SuperFreteProvedor
from core.logistica.providers.melhor_envio import MelhorEnvioProvedor
from core.logistica.providers.base import ErroProvedor


class ProvedorFake:
    def __init__(self, nome, cotacoes=None, erro=None):
        self.nome = nome
        self.cotacoes = cotacoes or []
        self.erro = erro

    def cotar(self, dados):
        if self.erro:
            from core.logistica.providers.base import ErroProvedor

            raise ErroProvedor(self.erro)
        return self.cotacoes


class TestFrete(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self._conns = []
        self.patcher = patch("config.get_db_connection")
        self.mock_get_db = self.patcher.start()

        def _get_conn():
            conn = sqlite3.connect(self.temp_db_path)
            self._conns.append(conn)
            return conn

        self.mock_get_db.side_effect = _get_conn
        self.licenca_patcher = patch(
            "core.logistica.acesso.logistica_liberada", return_value=True
        )
        self.licenca_patcher.start()
        garantir_estrutura_logistica()

    def tearDown(self):
        self.licenca_patcher.stop()
        self.patcher.stop()
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        os.remove(self.temp_db_path)

    def test_resultado_frete(self):
        self.assertEqual(calcular_resultado(20, 30), 10)
        self.assertEqual(calcular_resultado(20, 10), -10)
        self.assertEqual(calcular_resultado(20, 20), 0)
        self.assertEqual(calcular_resultado(20, 30, 25), 5)

    def test_migracao_add_colunas(self):
        garantir_estrutura_logistica()
        conn = self.mock_get_db()
        cols = {row[1] for row in conn.execute("PRAGMA table_info(envios)").fetchall()}
        conn.close()
        for nome in (
            "source_type",
            "source_id",
            "valor_cotado",
            "valor_cobrado_cliente",
            "custo_real_transportadora",
            "resultado_frete",
        ):
            self.assertIn(nome, cols)

    def test_persistir_envio_origem(self):
        envio_id = persistir_envio(
            {
                "provider": "superfrete",
                "provider_shipment_id": "abc",
                "valor_cotado": 20,
                "valor_cobrado_cliente": 30,
                "custo_real_transportadora": 20,
                "resultado_frete": 10,
                "status_envio": "CONTRATADO",
            },
            "PDV",
            7,
        )
        envio = obter_envio(envio_id)
        self.assertEqual(envio["source_type"], "PDV")
        self.assertEqual(envio["source_id"], 7)
        self.assertEqual(envio["valor_frete"], 30)
        self.assertEqual(envio["resultado_frete"], 10)

    def test_cotar_fretes_padrao_apenas_superfrete(self):
        """O padrão de cotação ao cliente não oferece Melhor Envio."""
        fake = ProvedorFake(
            "superfrete",
            cotacoes=[{"provider": "superfrete", "valor_cotado": 20, "transportadora": "Correios", "servico": "PAC"}],
        )
        erro = ProvedorFake("melhor_envio", erro="deveria ser ignorado no padrão")
        with patch("core.logistica.frete.obter_provedor", side_effect=lambda p, oficina_id=None: fake if p == "superfrete" else erro):
            cotacoes = cotar_fretes(
                {
                    "origem_cep": "01153000",
                    "destino_cep": "20020050",
                    "volumes": [{"peso_kg": 0.3, "altura_cm": 2, "largura_cm": 11, "comprimento_cm": 16}],
                }
            )
        self.assertEqual(len(cotacoes), 1)
        self.assertEqual(cotacoes[0]["provider"], "superfrete")

    def test_cotar_fretes_ignora_provedor_com_erro(self):
        fake = ProvedorFake(
            "superfrete",
            cotacoes=[
                {
                    "provider": "superfrete",
                    "valor_cotado": 20,
                    "transportadora": "Correios",
                    "servico": "PAC",
                }
            ],
        )
        erro = ProvedorFake("melhor_envio", erro="sem token")
        # Melhor Envio continua disponível internamente via lista explícita
        with patch("core.logistica.frete.obter_provedor", side_effect=lambda p, oficina_id=None: fake if p == "superfrete" else erro):
            cotacoes = cotar_fretes(
                {
                    "origem_cep": "01153000",
                    "destino_cep": "20020050",
                    "volumes": [
                        {
                            "peso_kg": 0.3,
                            "altura_cm": 2,
                            "largura_cm": 11,
                            "comprimento_cm": 16,
                        }
                    ],
                    "provedores": ["superfrete", "melhor_envio"],
                }
            )
        self.assertEqual(len(cotacoes), 1)
        self.assertEqual(cotacoes[0]["valor_cotado"], 20)

    def test_token_vem_do_ambiente(self):
        with patch.dict(os.environ, {"OFP_SUPERFRETE_TOKEN": "tok"}, clear=False):
            self.assertEqual(obter_token("superfrete"), "tok")

    def test_superfrete_cotacao_e_contratacao_preservam_multivolumes(self):
        volumes = [
            {
                "peso_kg": 0.5,
                "altura_cm": 10,
                "largura_cm": 20,
                "comprimento_cm": 30,
            },
            {
                "peso_kg": 1.25,
                "altura_cm": 40,
                "largura_cm": 30,
                "comprimento_cm": 20,
            },
        ]
        resposta_cotacao = [
            {
                "id": 2,
                "price": 31.5,
                "delivery_time": 4,
                "company": {"name": "Transportadora A"},
                "name": "SEDEX",
            }
        ]
        chamadas = []

        def requisitar(*args, **kwargs):
            chamadas.append((args, kwargs))
            if "/calculator" in args[1]:
                return resposta_cotacao
            if args[1].endswith("/cart"):
                return {"id": "pedido-2-volumes"}
            if args[1].endswith("/checkout"):
                return {}
            if args[1].endswith("/tag/print"):
                return {"url": "https://label.test/2"}
            return {"status": "paid", "tracking": "BR2"}

        with (
            patch(
                "core.logistica.providers.superfrete.obter_token",
                return_value="token",
            ),
            patch(
                "core.logistica.providers.superfrete.obter_base_url",
                return_value="https://sandbox.test",
            ),
            patch(
                "core.logistica.providers.superfrete.requisitar_json",
                side_effect=requisitar,
            ),
        ):
            provider = SuperFreteProvedor()
            cotacao = provider.cotar(
                {
                    "origem_cep": "07000000",
                    "destino_cep": "12345678",
                    "volumes": volumes,
                }
            )[0]
            provider.criar_etiqueta(
                {
                    "cotacao": cotacao,
                    "volumes": volumes,
                    "remetente": {"postal_code": "07000000"},
                    "destinatario": {"postal_code": "12345678"},
                    "valor_cobrado_cliente": 35,
                }
            )

        payload_cotacao = chamadas[0][0][3]
        payload_contratacao = chamadas[1][0][3]
        self.assertEqual(cotacao["origem_cep"], "07000000")
        self.assertEqual(cotacao["destino_cep"], "12345678")
        self.assertEqual(cotacao["valor_segurado"], 0)
        self.assertEqual(payload_cotacao["products"], [
            {
                "height": 10.0,
                "width": 20.0,
                "length": 30.0,
                "weight": 0.5,
                "quantity": 1,
            },
            {
                "height": 40.0,
                "width": 30.0,
                "length": 20.0,
                "weight": 1.25,
                "quantity": 1,
            },
        ])
        self.assertEqual(payload_contratacao["products"], payload_cotacao["products"])
        self.assertNotIn("volumes", payload_contratacao)

    def test_superfrete_rejeita_divergencia_antes_da_rede(self):
        from core.logistica.providers.base import ErroProvedor

        cotacao = {
            "service_id": 2,
            "provider": "superfrete",
            "origem_cep": "07000000",
            "destino_cep": "12345678",
            "valor_segurado": 0,
            "volumes_cotados": [
                {
                    "peso_kg": 1,
                    "altura_cm": 10,
                    "largura_cm": 20,
                    "comprimento_cm": 30,
                }
            ],
        }
        with (
            patch(
                "core.logistica.providers.superfrete.obter_token",
                return_value="token",
            ),
            patch(
                "core.logistica.providers.superfrete.requisitar_json"
            ) as requisitar,
        ):
            with self.assertRaisesRegex(ErroProvedor, "divergem"):
                SuperFreteProvedor().criar_etiqueta(
                    {
                        "cotacao": cotacao,
                        "volumes": [
                            {
                                "peso_kg": 2,
                                "altura_cm": 10,
                                "largura_cm": 20,
                                "comprimento_cm": 30,
                            }
                        ],
                    }
                )
            requisitar.assert_not_called()

    def test_provedores_rejeitam_rota_alterada_antes_do_http(self):
        volume = {
            "peso_kg": 1,
            "altura_cm": 10,
            "largura_cm": 20,
            "comprimento_cm": 30,
        }
        for provedor, modulo_nome in (
            (SuperFreteProvedor(), "superfrete"),
            (MelhorEnvioProvedor(), "melhor_envio"),
        ):
            with self.subTest(provedor=modulo_nome):
                with (
                    patch(
                        f"core.logistica.providers.{modulo_nome}.obter_token",
                        return_value="token",
                    ),
                    patch(
                        f"core.logistica.providers.{modulo_nome}.requisitar_json"
                    ) as requisitar,
                ):
                    with self.assertRaisesRegex(ErroProvedor, "rota"):
                        provedor.criar_etiqueta(
                            {
                                "cotacao": {
                                    "provider": modulo_nome,
                                    "service_id": 2,
                                    "origem_cep": "07000000",
                                    "destino_cep": "12345678",
                                    "valor_segurado": 0,
                                    "volumes_cotados": [volume],
                                },
                                "volumes": [volume],
                                "remetente": {"postal_code": "07000000"},
                                "destinatario": {
                                    "postal_code": "99999999"
                                },
                                "valor_segurado": 0,
                            }
                        )
                    requisitar.assert_not_called()

    def test_provedores_rejeitam_valor_declarado_nao_zero(self):
        volume = {
            "peso_kg": 1,
            "altura_cm": 10,
            "largura_cm": 20,
            "comprimento_cm": 30,
        }
        for provedor, modulo_nome in (
            (SuperFreteProvedor(), "superfrete"),
            (MelhorEnvioProvedor(), "melhor_envio"),
        ):
            with self.subTest(provedor=modulo_nome):
                with (
                    patch(
                        f"core.logistica.providers.{modulo_nome}.obter_token",
                        return_value="token",
                    ),
                    patch(
                        f"core.logistica.providers.{modulo_nome}.requisitar_json"
                    ) as requisitar,
                ):
                    with self.assertRaisesRegex(
                        ErroProvedor, "Valor declarado"
                    ):
                        provedor.criar_etiqueta(
                            {
                                "cotacao": {
                                    "provider": modulo_nome,
                                    "service_id": 2,
                                    "origem_cep": "07000000",
                                    "destino_cep": "12345678",
                                    "valor_segurado": 10,
                                    "volumes_cotados": [volume],
                                },
                                "volumes": [volume],
                                "remetente": {"postal_code": "07000000"},
                                "destinatario": {
                                    "postal_code": "12345678"
                                },
                                "valor_segurado": 10,
                            }
                        )
                    requisitar.assert_not_called()

    def test_provedores_rejeitam_servico_alterado_antes_do_http(self):
        volume = {
            "peso_kg": 1,
            "altura_cm": 10,
            "largura_cm": 20,
            "comprimento_cm": 30,
        }
        for provedor, modulo_nome in (
            (SuperFreteProvedor(), "superfrete"),
            (MelhorEnvioProvedor(), "melhor_envio"),
        ):
            with self.subTest(provedor=modulo_nome):
                with (
                    patch(
                        f"core.logistica.providers.{modulo_nome}.obter_token",
                        return_value="token",
                    ),
                    patch(
                        f"core.logistica.providers.{modulo_nome}.requisitar_json"
                    ) as requisitar,
                ):
                    with self.assertRaisesRegex(
                        ErroProvedor, "serviço selecionado"
                    ):
                        provedor.criar_etiqueta(
                            {
                                "cotacao": {
                                    "provider": modulo_nome,
                                    "service_id": 3,
                                    "service_id_cotado": 2,
                                    "origem_cep": "07000000",
                                    "destino_cep": "12345678",
                                    "valor_segurado": 0,
                                    "volumes_cotados": [volume],
                                },
                                "volumes": [volume],
                                "remetente": {"postal_code": "07000000"},
                                "destinatario": {
                                    "postal_code": "12345678"
                                },
                                "valor_segurado": 0,
                            }
                        )
                    requisitar.assert_not_called()

    def test_superfrete_persiste_checkpoints_e_id_apos_cart(self):
        from core.logistica.providers.base import ErroProvedor

        checkpoints = []
        chamadas_checkout = 0

        def requisitar(metodo, url, *_args, **_kwargs):
                nonlocal chamadas_checkout
                if url.endswith("/cart"):
                    return {"id": "pedido-checkpoint"}
                if url.endswith("/checkout"):
                    chamadas_checkout += 1
                    raise ErroProvedor("timeout após carrinho")
                self.fail(f"Etapa inesperada: {metodo} {url}")

        with (
                patch(
                    "core.logistica.providers.superfrete.obter_token",
                    return_value="token",
                ),
                patch(
                    "core.logistica.providers.superfrete.obter_base_url",
                    return_value="https://sandbox.test",
                ),
                patch(
                    "core.logistica.providers.superfrete.requisitar_json",
                    side_effect=requisitar,
                ),
        ):
                with self.assertRaises(ErroProvedor) as erro:
                    SuperFreteProvedor().criar_etiqueta(
                        {
                            "cotacao": {
                                "service_id": 2,
                                "provider": "superfrete",
                                "origem_cep": "07000000",
                                "destino_cep": "12345678",
                                "valor_segurado": 0,
                                "volumes_cotados": [
                                    {
                                        "peso_kg": 1,
                                        "altura_cm": 10,
                                        "largura_cm": 20,
                                        "comprimento_cm": 30,
                                    }
                                ],
                            },
                            "volumes": [
                                {
                                    "peso_kg": 1,
                                    "altura_cm": 10,
                                    "largura_cm": 20,
                                    "comprimento_cm": 30,
                                }
                            ],
                            "remetente": {"postal_code": "07000000"},
                            "destinatario": {"postal_code": "12345678"},
                            "valor_segurado": 0,
                            "_registrar_checkpoint": lambda etapa, dados: (
                                checkpoints.append((etapa, dados))
                            ),
                        }
                    )
        self.assertEqual(
                erro.exception.payload["provider_operation_id"],
                "pedido-checkpoint",
        )
        self.assertEqual(
                [etapa for etapa, _dados in checkpoints],
                ["CARRINHO_CRIADO", "CHECKOUT_INICIADO"],
        )
        self.assertTrue(
                all(
                    dados["provider_operation_id"] == "pedido-checkpoint"
                    for _etapa, dados in checkpoints
                )
        )
        self.assertEqual(chamadas_checkout, 1)

    def test_melhor_envio_rejeita_volumes_divergentes_antes_do_http(self):
        volumes = [
            {
                "peso_kg": 1,
                "altura_cm": 10,
                "largura_cm": 20,
                "comprimento_cm": 30,
            },
            {
                "peso_kg": 2,
                "altura_cm": 30,
                "largura_cm": 20,
                "comprimento_cm": 10,
            },
        ]
        casos = [
            [dict(volumes[0], peso_kg=3), volumes[1]],
            [dict(volumes[0], altura_cm=11), volumes[1]],
            [volumes[0]],
            [*volumes, dict(volumes[0])],
        ]
        with (
            patch(
                "core.logistica.providers.melhor_envio.obter_token",
                return_value="token",
            ),
            patch(
                "core.logistica.providers.melhor_envio.requisitar_json"
            ) as requisitar,
        ):
            for atuais in casos:
                with self.subTest(volumes=atuais):
                    with self.assertRaisesRegex(
                        ErroProvedor, "nova cotação"
                    ):
                        MelhorEnvioProvedor().criar_etiqueta(
                            {
                                "cotacao": {
                                    "service_id": 2,
                                    "provider": "melhor_envio",
                                    "origem_cep": "07000000",
                                    "destino_cep": "12345678",
                                    "valor_segurado": 0,
                                    "volumes_cotados": volumes,
                                },
                                "volumes": atuais,
                                "remetente": {"postal_code": "07000000"},
                                "destinatario": {"postal_code": "12345678"},
                                "valor_segurado": 0,
                            }
                        )
            requisitar.assert_not_called()

    def test_melhor_envio_volumes_identicos_persistem_checkpoints(self):
        volumes = [
            {
                "peso_kg": 1,
                "altura_cm": 10,
                "largura_cm": 20,
                "comprimento_cm": 30,
            }
        ]
        checkpoints = []
        chamadas = []

        def requisitar(_metodo, url, *_args, **_kwargs):
            chamadas.append(url)
            if url.endswith("/cart"):
                return {"id": "me-checkpoint"}
            if url.endswith("/checkout"):
                raise ErroProvedor("timeout checkout")
            self.fail(f"URL inesperada: {url}")

        with (
            patch(
                "core.logistica.providers.melhor_envio.obter_token",
                return_value="token",
            ),
            patch(
                "core.logistica.providers.melhor_envio.obter_base_url",
                return_value="https://sandbox.test",
            ),
            patch(
                "core.logistica.providers.melhor_envio.requisitar_json",
                side_effect=requisitar,
            ),
        ):
            with self.assertRaises(ErroProvedor) as erro:
                MelhorEnvioProvedor().criar_etiqueta(
                    {
                        "cotacao": {
                            "service_id": 2,
                            "provider": "melhor_envio",
                            "origem_cep": "07000000",
                            "destino_cep": "12345678",
                            "valor_segurado": 0,
                            "volumes_cotados": volumes,
                        },
                        "volumes": [dict(volumes[0])],
                        "remetente": {"postal_code": "07000000"},
                        "destinatario": {"postal_code": "12345678"},
                        "_registrar_checkpoint": lambda etapa, dados: (
                            checkpoints.append((etapa, dados))
                        ),
                    }
                )
        self.assertEqual(
            erro.exception.payload["provider_operation_id"],
            "me-checkpoint",
        )
        self.assertEqual(
            [etapa for etapa, _dados in checkpoints],
            ["CARRINHO_CRIADO", "CHECKOUT_INICIADO"],
        )
        self.assertEqual(sum(url.endswith("/checkout") for url in chamadas), 1)


if __name__ == "__main__":
    unittest.main()