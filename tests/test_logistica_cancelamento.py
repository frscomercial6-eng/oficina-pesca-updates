# -*- coding: utf-8 -*-
"""Testes de cancelamento de envios logísticos (FASE 4B).

Funções puras com mocks; não acessam provedores reais nem credenciais de produção.
"""

import os
import sys
import unittest
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from core.logistica.frete import cancelar_envio
from core.logistica.providers.base import ErroProvedor, ErroProvedorLocal
from core.logistica.providers.superfrete import SuperFreteProvedor
from core.logistica.providers.melhor_envio import MelhorEnvioProvedor


class TestCancelamentoProvedorBase(unittest.TestCase):
    """O contrato base não suporta cancelamento externo por padrão."""

    def test_base_levanta_erro_local(self):
        from core.logistica.providers.base import ProvedorBase

        class P(ProvedorBase):
            nome = "teste"

        p = P()
        with self.assertRaises(ErroProvedorLocal):
            p.cancelar({"provider_shipment_id": "x"})


class TestCancelamentoSuperFrete(unittest.TestCase):
    """SuperFrete: sem endpoint de cancelamento documentado (bloqueio registrado)."""

    def test_levanta_erro_local(self):
        with patch(
            "core.logistica.acesso.logistica_liberada", return_value=True
        ):
            provider = SuperFreteProvedor()
            with self.assertRaises(ErroProvedorLocal) as ctx:
                provider.cancelar({"provider_shipment_id": "ord-123"})
        self.assertIn("não documentado", str(ctx.exception))


class TestCancelamentoMelhorEnvio(unittest.TestCase):
    """Melhor Envio: sem endpoint de cancelamento documentado (bloqueio registrado)."""

    def test_levanta_erro_local(self):
        with patch(
            "core.logistica.acesso.logistica_liberada", return_value=True
        ):
            provider = MelhorEnvioProvedor()
            with self.assertRaises(ErroProvedorLocal) as ctx:
                provider.cancelar({"provider_shipment_id": "ord-123"})
        self.assertIn("não documentado", str(ctx.exception))


class TestCancelarEnvioOrquestracao(unittest.TestCase):
    """Orquestração de cancelamento via frete.cancelar_envio."""

    def test_provider_obrigatorio(self):
        with patch(
            "core.logistica.acesso.logistica_liberada", return_value=True
        ):
            with self.assertRaises(ErroProvedor):
                cancelar_envio({})

    def test_provedor_sem_suporte_propaga_erro_local(self):
        with patch(
            "core.logistica.acesso.logistica_liberada", return_value=True
        ), patch(
            "core.logistica.frete.obter_provedor",
            return_value=SuperFreteProvedor(),
        ):
            with self.assertRaises(ErroProvedorLocal):
                cancelar_envio(
                    {"provider": "superfrete", "provider_shipment_id": "ord-123"}
                )

    def test_cancelamento_externo_sucesso(self):
        """Se um provedor implementar cancelar, o fluxo deve funcionar."""
        from core.logistica.providers.base import ProvedorBase

        class ProvedorComCancelar(ProvedorBase):
            nome = "teste_cancelar"

            def cancelar(self, envio):
                return {
                    "provider": self.nome,
                    "provider_shipment_id": str(
                        envio.get("provider_shipment_id") or ""
                    ),
                    "status": "CANCELADO",
                    "cancelado_em": "2026-01-01T00:00:00Z",
                }

        with patch(
            "core.logistica.acesso.logistica_liberada", return_value=True
        ), patch(
            "core.logistica.frete.obter_provedor",
            return_value=ProvedorComCancelar(),
        ):
            resultado = cancelar_envio(
                {
                    "provider": "teste_cancelar",
                    "provider_shipment_id": "ord-999",
                    "oficina_id": "oficina-1",
                }
            )
        self.assertEqual(resultado["status"], "CANCELADO")
        self.assertEqual(resultado["provider_shipment_id"], "ord-999")
