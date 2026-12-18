# -*- coding: utf-8 -*-
"""Testes do controle de acesso do módulo FRS Logística (Etapa 3B).

Cobre a matriz de elegibilidade de licença e os perfis autorizados,
utilizando mocks (nenhuma licença real é utilizada).
"""

import os
import sys
import unittest
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from types import SimpleNamespace
from unittest.mock import Mock

from core.logistica.acesso import (
    MENSAGEM_LICENCA_INATIVA,
    logistica_liberada,
    pode_acessar_logistica,
    pode_abrir_interface_logistica,
    pode_abrir_interface_logistica_visual,
)
from core.logistica.acesso import LicencaLogisticaInativa


class TestLogisticaAcesso(unittest.TestCase):
    def _status(self, **kwargs):
        base = {"licenca_ativa": True, "bloqueada": False, "tipo": "MENSAL"}
        base.update(kwargs)
        return base

    def _logistica(self, status=None, side_effect=None):
        if side_effect is not None:
            return patch(
                "config.obter_status_acesso_centralizado",
                side_effect=side_effect,
            )
        return patch(
            "config.obter_status_acesso_centralizado",
            return_value=status,
        )

    # -- Licença -----------------------------------------------------------

    def test_tipos_comerciais_conhecidos_e_futuros_liberam(self):
        for tipo in (
            "MENSAL",
            "TRIMESTRAL",
            "SEMESTRAL",
            "ANUAL",
            "PROMOCIONAL",
            "TOKEN",
            "PERMANENTE",
            "CORPORATIVA_FUTURA",
        ):
            with self.subTest(tipo=tipo):
                with self._logistica(self._status(tipo=tipo)):
                    self.assertTrue(logistica_liberada())

    def test_pagante_ativa_libera(self):
        with self._logistica(self._status(tipo="MENSAL")):
            self.assertTrue(logistica_liberada())

    def test_permanente_valida_libera(self):
        with self._logistica(self._status(tipo="PERMANENTE")):
            self.assertTrue(logistica_liberada())

    def test_trial_bloqueia_mesmo_com_ativa_true(self):
        status = self._status(licenca_ativa=False, tipo="TRIAL")
        status["ativa"] = True
        with self._logistica(status):
            self.assertFalse(logistica_liberada())

    def test_inativa_bloqueia(self):
        with self._logistica(self._status(tipo="INATIVA")):
            self.assertFalse(logistica_liberada())

    def test_tipo_comercial_futuro_nao_esta_em_allowlist(self):
        with self._logistica(self._status(tipo="QUALQUER_MODALIDADE_VALIDA")):
            self.assertTrue(logistica_liberada())

    def test_tipo_vazio_bloqueia(self):
        with self._logistica(self._status(tipo="")):
            self.assertFalse(logistica_liberada())

    def test_sem_licenca_bloqueia(self):
        with self._logistica(self._status(licenca_ativa=False, bloqueada=True, tipo="INATIVA")):
            self.assertFalse(logistica_liberada())

    def test_licenca_invalida_bloqueia(self):
        with self._logistica(self._status(licenca_ativa=False, bloqueada=True, tipo="INATIVA")):
            self.assertFalse(logistica_liberada())

    def test_licenca_vencida_bloqueia(self):
        with self._logistica(self._status(licenca_ativa=False, bloqueada=True, tipo="INATIVA")):
            self.assertFalse(logistica_liberada())

    def test_bloqueio_centralizado_bloqueia(self):
        with self._logistica(self._status(licenca_ativa=True, bloqueada=True, tipo="MENSAL")):
            self.assertFalse(logistica_liberada())

    def test_tipo_ausente_bloqueia(self):
        status = self._status()
        status.pop("tipo")
        with self._logistica(status):
            self.assertFalse(logistica_liberada())

    def test_licenca_ativa_diferente_de_true_bloqueia(self):
        with self._logistica(self._status(licenca_ativa="True")):
            self.assertFalse(logistica_liberada())
        with self._logistica(self._status(licenca_ativa=1)):
            self.assertFalse(logistica_liberada())

    def test_bloqueada_diferente_de_false_bloqueia(self):
        with self._logistica(self._status(bloqueada=0)):
            self.assertFalse(logistica_liberada())
        with self._logistica(self._status(bloqueada=None)):
            self.assertFalse(logistica_liberada())

    def test_estado_inconsistente_bloqueia(self):
        status = self._status()
        status["bloqueada"] = None
        with self._logistica(status):
            self.assertFalse(logistica_liberada())

    def test_status_nao_dict_bloqueia(self):
        with self._logistica(status=None):
            # return_value None (não é dict)
            self.assertFalse(logistica_liberada())

    def test_erro_na_consulta_bloqueia(self):
        with self._logistica(side_effect=RuntimeError("falha")):
            self.assertFalse(logistica_liberada())

    # -- Perfis ------------------------------------------------------------

    def test_todos_os_perfis_com_licenca_ativa_liberam(self):
        for perfil in ("ADMIN", "OFICINA", "VENDEDOR", "QUALQUER", ""):
            with self.subTest(perfil=perfil):
                with self._logistica(self._status(tipo="MENSAL")):
                    self.assertTrue(pode_acessar_logistica(perfil))

    def test_perfil_elegivel_sem_licenca_bloqueia(self):
        with self._logistica(self._status(licenca_ativa=False, bloqueada=True, tipo="INATIVA")):
            self.assertFalse(pode_acessar_logistica("ADMIN"))

    def test_todos_os_perfis_sem_licenca_bloqueiam(self):
        for perfil in ("ADMIN", "OFICINA", "VENDEDOR", "QUALQUER", ""):
            with self.subTest(perfil=perfil):
                with self._logistica(
                    self._status(
                        licenca_ativa=False,
                        bloqueada=True,
                        tipo="INATIVA",
                    )
                ):
                    self.assertFalse(pode_acessar_logistica(perfil))

    def test_interface_visual_requer_contexto_banco_e_marcador(
        self, tmp_path=None
    ):
        import sqlite3
        import tempfile
        from pathlib import Path
        import core.logistica.acesso as acesso

        raiz = Path(tempfile.mkdtemp(prefix="frs-ui-visual-"))
        banco = raiz / "oficina_visual.db"
        with sqlite3.connect(banco) as conn:
            conn.execute(
                "CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)"
            )
            conn.execute(
                "INSERT INTO configuracoes VALUES ('visual_audit_synthetic_v1','1')"
            )
            conn.commit()
        with patch.dict(
            os.environ,
            {
                "OFP_VISUAL_AUDIT": "1",
                "OFP_VISUAL_AUDIT_ROOT": str(raiz),
            },
            clear=False,
        ), patch(
            "core.logistica.acesso.config.CAMINHO_BANCO",
            str(banco),
        ), patch(
            "rede_validacao.auditoria_visual_ativa",
            return_value=True,
        ):
            self.assertTrue(pode_abrir_interface_logistica_visual())
            self.assertTrue(pode_abrir_interface_logistica("VENDEDOR"))

    def test_variavel_visual_isolada_nao_libera_interface(self):
        with patch.dict(
            os.environ, {"OFP_VISUAL_AUDIT": "1"}, clear=False
        ), patch(
            "rede_validacao.auditoria_visual_ativa",
            return_value=False,
        ):
            self.assertFalse(pode_abrir_interface_logistica_visual())

    def test_banco_sem_marcador_nao_libera_interface_visual(self):
        import sqlite3
        import tempfile
        from pathlib import Path

        raiz = Path(tempfile.mkdtemp(prefix="frs-ui-visual-real-"))
        banco = raiz / "oficina_visual.db"
        with sqlite3.connect(banco) as conn:
            conn.execute(
                "CREATE TABLE configuracoes (chave TEXT PRIMARY KEY, valor TEXT)"
            )
            conn.commit()
        with patch.dict(
            os.environ,
            {
                "OFP_VISUAL_AUDIT": "1",
                "OFP_VISUAL_AUDIT_ROOT": str(raiz),
            },
            clear=False,
        ), patch(
            "core.logistica.acesso.config.CAMINHO_BANCO",
            str(banco),
        ), patch(
            "rede_validacao.auditoria_visual_ativa",
            return_value=True,
        ):
            self.assertFalse(pode_abrir_interface_logistica_visual())

    def test_banco_fora_da_raiz_nao_libera_interface_visual(self):
        with patch.dict(
            os.environ,
            {
                "OFP_VISUAL_AUDIT": "1",
                "OFP_VISUAL_AUDIT_ROOT": r"C:\\Temp\\FRS_VISUAL",
            },
            clear=False,
        ), patch(
            "core.logistica.acesso.config.CAMINHO_BANCO",
            r"C:\\Repositorio\\oficina.db",
        ), patch(
            "rede_validacao.auditoria_visual_ativa",
            return_value=True,
        ):
            self.assertFalse(pode_abrir_interface_logistica_visual())

    def test_operacoes_externas_continuam_bloqueadas_no_visual(self):
        import core.logistica.frete as frete

        with patch(
            "core.logistica.acesso.pode_abrir_interface_logistica_visual",
            return_value=True,
        ), patch(
            "core.logistica.acesso.logistica_liberada",
            return_value=False,
        ), patch(
            "core.logistica.frete.obter_provedor"
        ) as obter:
            with self.assertRaisesRegex(
                PermissionError, MENSAGEM_LICENCA_INATIVA
            ):
                frete.cotar_fretes(
                    {
                        "origem_cep": "07000000",
                        "destino_cep": "12345678",
                        "volumes": [
                            {
                                "peso_kg": 1,
                                "altura_cm": 1,
                                "largura_cm": 1,
                                "comprimento_cm": 1,
                            }
                        ],
                    }
                )
            obter.assert_not_called()

    def test_pdv_e_os_exibem_mesma_mensagem_sem_licenca(self):
        import pdv
        import tela_os

        mensagens_pdv = []
        with patch(
            "core.logistica.acesso.pode_acessar_logistica",
            return_value=False,
        ), patch.object(
            pdv.messagebox,
            "showwarning",
            side_effect=lambda *_args, **kwargs: mensagens_pdv.append(
                _args[1]
            ),
        ):
            pdv.FrmPDV._abrir_frete(
                SimpleNamespace(master=SimpleNamespace(role="VENDEDOR"))
            )

        mensagens_os = []
        fake_os = SimpleNamespace(
            _logistica_os_em_andamento=False,
            master=SimpleNamespace(role="VENDEDOR"),
            num_oc=701,
        )
        with patch(
            "core.logistica.os_integration.obter_estado_logistica_os",
            side_effect=PermissionError(MENSAGEM_LICENCA_INATIVA),
        ), patch.object(
            tela_os.messagebox,
            "showwarning",
            side_effect=lambda *_args, **kwargs: mensagens_os.append(
                _args[1]
            ),
        ):
            tela_os.FrmOS._abrir_frete_os(fake_os)

        self.assertEqual(mensagens_pdv, [MENSAGEM_LICENCA_INATIVA])
        self.assertEqual(mensagens_os, [MENSAGEM_LICENCA_INATIVA])
        self.assertEqual(
            mensagens_os,
            mensagens_pdv,
        )
        self.assertEqual(
            MENSAGEM_LICENCA_INATIVA,
            "Acesso à logística não autorizado: licença não ativa. "
            "Para utilizar o FRS Logística, favor contratar uma licença.",
        )
        self.assertNotIn("perfil", MENSAGEM_LICENCA_INATIVA)

    def _provedor_mock(self):
        return Mock(
            cotar=Mock(return_value=[]),
            criar_etiqueta=Mock(return_value={"provider_shipment_id": "x"}),
            rastrear=Mock(return_value={"status": "CONTRATADO", "eventos": []}),
        )

    def test_operacoes_publicas_validam_licenca_diretamente(self):
        import core.logistica.frete as frete

        dados_cotacao = {
            "origem_cep": "07000000",
            "destino_cep": "12345678",
            "volumes": [
                {
                    "peso_kg": 1,
                    "altura_cm": 1,
                    "largura_cm": 1,
                    "comprimento_cm": 1,
                }
            ],
            "provedores": ["superfrete"],
        }
        envio = {"provider": "superfrete"}
        for status in (
            self._status(tipo="INATIVA", licenca_ativa=False, bloqueada=True),
            self._status(tipo="TRIAL", licenca_ativa=False, bloqueada=False),
            self._status(tipo="MENSAL", licenca_ativa=False, bloqueada=True),
            self._status(tipo="PERMANENTE", licenca_ativa=True, bloqueada=True),
        ):
            with self.subTest(status=status):
                with self._logistica(status), patch(
                    "core.logistica.frete.obter_provedor",
                    return_value=self._provedor_mock(),
                ):
                    with self.assertRaisesRegex(
                        PermissionError, MENSAGEM_LICENCA_INATIVA
                    ):
                        frete.cotar_fretes(dados_cotacao)
                    with self.assertRaisesRegex(
                        PermissionError, MENSAGEM_LICENCA_INATIVA
                    ):
                        frete.criar_etiqueta(envio)
                    with self.assertRaisesRegex(
                        PermissionError, MENSAGEM_LICENCA_INATIVA
                    ):
                        frete.rastrear_envio(envio)

    def test_operacoes_publicas_e_wrappers_liberam_com_licenca(self):
        import core.logistica.frete as frete
        import core.logistica.service as service

        provedor = self._provedor_mock()
        provedor.cotar.return_value = [{"provider": "superfrete"}]
        dados_cotacao = {
            "origem_cep": "07000000",
            "destino_cep": "12345678",
            "volumes": [
                {
                    "peso_kg": 1,
                    "altura_cm": 1,
                    "largura_cm": 1,
                    "comprimento_cm": 1,
                }
            ],
            "provedores": ["superfrete"],
        }
        envio = {"provider": "superfrete"}
        for perfil in ("ADMIN", "OFICINA", "VENDEDOR", "QUALQUER"):
            with self.subTest(perfil=perfil):
                with self._logistica(
                    self._status(tipo="MODALIDADE_FUTURA", licenca_ativa=True)
                ), patch(
                    "core.logistica.frete.obter_provedor",
                    return_value=provedor,
                ):
                    self.assertEqual(
                        frete.cotar_fretes(dados_cotacao),
                        [{"provider": "superfrete"}],
                    )
                    frete.criar_etiqueta(envio)
                    frete.rastrear_envio(envio)
                    service.cotar_frete(dados_cotacao)
                    service.criar_etiqueta(envio)
                    service.rastrear_envio(envio)

    def test_licenca_revogada_entre_cotacao_e_contratacao(self):
        import core.logistica.frete as frete

        provedor = self._provedor_mock()
        provedor.cotar.return_value = [{"provider": "superfrete"}]
        estados = iter(
            [
                self._status(tipo="MENSAL"),
                self._status(
                    tipo="MENSAL", licenca_ativa=False, bloqueada=True
                ),
            ]
        )
        with patch(
            "config.obter_status_acesso_centralizado",
            side_effect=lambda: next(estados),
        ), patch(
            "core.logistica.frete.obter_provedor",
            return_value=provedor,
        ):
            frete.cotar_fretes(
                {
                    "origem_cep": "07000000",
                    "destino_cep": "12345678",
                    "volumes": [
                        {
                            "peso_kg": 1,
                            "altura_cm": 1,
                            "largura_cm": 1,
                            "comprimento_cm": 1,
                        }
                    ],
                    "provedores": ["superfrete"],
                }
            )
            with self.assertRaisesRegex(
                PermissionError, MENSAGEM_LICENCA_INATIVA
            ):
                frete.criar_etiqueta({"provider": "superfrete"})

        provedor.criar_etiqueta.assert_not_called()

    def test_provider_direto_e_obter_provider_exigem_licenca(self):
        from core.logistica.providers.base import obter_provedor

        status_bloqueado = self._status(
            tipo="INATIVA", licenca_ativa=False, bloqueada=True
        )
        with self._logistica(status_bloqueado):
            for nome in ("superfrete", "melhor_envio", "correios"):
                provider = obter_provedor(nome)
                with self.subTest(provider=nome, operacao="cotar"):
                    with self.assertRaisesRegex(
                        PermissionError, MENSAGEM_LICENCA_INATIVA
                    ):
                        provider.cotar({})
                with self.subTest(provider=nome, operacao="contratar"):
                    with self.assertRaisesRegex(
                        PermissionError, MENSAGEM_LICENCA_INATIVA
                    ):
                        provider.criar_etiqueta({})
                with self.subTest(provider=nome, operacao="rastrear"):
                    with self.assertRaisesRegex(
                        PermissionError, MENSAGEM_LICENCA_INATIVA
                    ):
                        provider.rastrear({})

    def test_abrir_url_logistica_revalida_licenca(self):
        import tela_os

        parent = object()
        avisos = []
        with patch(
            "core.logistica.acesso.logistica_liberada",
            return_value=False,
        ), patch.object(
            tela_os.webbrowser, "open"
        ) as abrir, patch.object(
            tela_os.messagebox,
            "showwarning",
            side_effect=lambda *_args, **_kwargs: avisos.append(_args[1]),
        ):
            resultado = tela_os.FrmOS._abrir_url_logistica(
                SimpleNamespace(), "https://rastreio.test/envio", parent
            )
        self.assertFalse(resultado)
        abrir.assert_not_called()
        self.assertEqual(avisos, [MENSAGEM_LICENCA_INATIVA])

    def test_abrir_url_logistica_com_licenca_ativa(self):
        import tela_os

        with patch(
            "core.logistica.acesso.logistica_liberada",
            return_value=True,
        ), patch.object(
            tela_os.webbrowser, "open", return_value=True
        ) as abrir:
            resultado = tela_os.FrmOS._abrir_url_logistica(
                SimpleNamespace(), "https://rastreio.test/envio"
            )
        self.assertTrue(resultado)
        abrir.assert_called_once_with("https://rastreio.test/envio")

    def test_cancelar_reserva_revogada_exibe_mensagem_central(self):
        import tela_os

        avisos = []
        cancelar = Mock(side_effect=LicencaLogisticaInativa())
        with patch.object(
            tela_os.messagebox,
            "showwarning",
            side_effect=lambda *_args, **_kwargs: avisos.append(_args[1]),
        ):
            resultado = tela_os.FrmOS._cancelar_reserva_logistica(
                SimpleNamespace(),
                cancelar,
                701,
                "VENDEDOR",
                "op-1",
            )
        self.assertFalse(resultado)
        self.assertEqual(avisos, [MENSAGEM_LICENCA_INATIVA])

if __name__ == "__main__":
    unittest.main()