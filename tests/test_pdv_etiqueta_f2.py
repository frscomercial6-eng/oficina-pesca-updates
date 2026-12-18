# -*- coding: utf-8 -*-
"""F2 Logística: PDV recupera/reimprime a etiqueta já contratada sem
nova contratação (cache local ou URL persistida). Somente mocks.
"""

import json
import os
import string
import sys
import unittest
from unittest.mock import Mock, patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import pdv  # noqa: E402


def _instancia(envio):
    inst = object.__new__(pdv.FrmPDV)
    inst._envio_atual_pdv = Mock(return_value=envio)
    return inst


def _envio(**kw):
    base = {
        "id": 5,
        "provider": "melhor_envio",
        "provider_shipment_id": "ord-1",
        "tracking_url": "https://exemplo/etiqueta.pdf",
        "status_envio": "CONTRATADO",
    }
    base.update(kw)
    return base


class TestGerarEtiquetaPDV(unittest.TestCase):
    def _rodar(self, inst, licenca=True):
        """Patcha tudo e devolve os mocks relevantes."""
        ctxs = [
            patch("core.logistica.acesso.pode_acessar_logistica", return_value=licenca),
            patch.object(pdv.messagebox, "showinfo"),
            patch.object(pdv.messagebox, "showwarning"),
            patch.object(pdv.messagebox, "showerror"),
            patch("core.logistica.impressao_etiqueta.caminho_etiqueta_local"),
            patch("core.logistica.impressao_etiqueta.baixar_etiqueta"),
            patch("core.logistica.frete.criar_etiqueta"),
            patch("core.logistica.pdv_integration.contratar_frete_pdv"),
            patch("core.logistica.repository.atualizar_envio"),
        ]
        mocks = [c.start() for c in ctxs]
        self.addCleanup(lambda: [c.stop() for c in ctxs])
        inst._acao_gerar_etiqueta_pdv()
        return {
            "licenca": mocks[0],
            "info": mocks[1],
            "warning": mocks[2],
            "error": mocks[3],
            "cache": mocks[4],
            "baixar": mocks[5],
            "criar": mocks[6],
            "contratar": mocks[7],
            "atualizar": mocks[8],
        }

    def _sem_contratar(self, m):
        m["criar"].assert_not_called()
        m["contratar"].assert_not_called()

    def test_1b_cache_hit_nao_baixa_nem_contrata(self):
        inst = _instancia(_envio())
        with patch("core.logistica.acesso.pode_acessar_logistica", return_value=True), \
            patch.object(pdv.messagebox, "showinfo") as info, \
            patch("core.logistica.impressao_etiqueta.caminho_etiqueta_local",
                  return_value="/cache/etiqueta_melhor_envio_ord-1_ab.pdf") as cache, \
            patch("core.logistica.impressao_etiqueta.baixar_etiqueta") as baixar, \
            patch("core.logistica.frete.criar_etiqueta") as criar, \
            patch("core.logistica.pdv_integration.contratar_frete_pdv") as contratar:
            inst._acao_gerar_etiqueta_pdv()
        cache.assert_called_once_with("melhor_envio", "ord-1")
        baixar.assert_not_called()
        criar.assert_not_called()
        contratar.assert_not_called()
        info.assert_called_once()
        self.assertIn("etiqueta_melhor_envio_ord-1_ab.pdf", info.call_args.args[1])

    def test_2_recuperacao_sem_cache_via_url_persistida(self):
        inst = _instancia(_envio())
        with patch("core.logistica.acesso.pode_acessar_logistica", return_value=True), \
            patch.object(pdv.messagebox, "showinfo") as info, \
            patch("core.logistica.impressao_etiqueta.caminho_etiqueta_local", return_value=None), \
            patch("core.logistica.impressao_etiqueta.baixar_etiqueta",
                  return_value={"caminho": "/cache/x.pdf", "formato": "pdf"}) as baixar, \
            patch("core.logistica.repository.atualizar_envio") as atualizar, \
            patch("core.logistica.frete.criar_etiqueta") as criar, \
            patch("core.logistica.pdv_integration.contratar_frete_pdv") as contratar:
            inst._acao_gerar_etiqueta_pdv()
        baixar.assert_called_once_with(
            "https://exemplo/etiqueta.pdf", "melhor_envio", "ord-1"
        )
        atualizar.assert_called_once_with(5, {"status_envio": "ETIQUETA_GERADA"})
        criar.assert_not_called()
        contratar.assert_not_called()
        info.assert_called_once()

    def test_3_provedor_superfrete_identificado(self):
        inst = _instancia(_envio(provider="superfrete", provider_shipment_id="sf-9",
                                  tracking_url=""))
        with patch("core.logistica.acesso.pode_acessar_logistica", return_value=True), \
            patch.object(pdv.messagebox, "showinfo"), \
            patch("core.logistica.impressao_etiqueta.caminho_etiqueta_local",
                  return_value="/cache/e.pdf") as cache:
            inst._acao_gerar_etiqueta_pdv()
        cache.assert_called_once_with("superfrete", "sf-9")

    def test_4_venda_sem_contratacao(self):
        inst = _instancia(None)
        m = self._rodar(inst)
        m["warning"].assert_called_once()
        m["cache"].assert_not_called()
        self._sem_contratar(m)

    def test_4b_sem_identificador_externo(self):
        inst = _instancia(_envio(provider_shipment_id=""))
        m = self._rodar(inst)
        m["error"].assert_called_once()
        m["cache"].assert_not_called()
        self._sem_contratar(m)

    def test_5_etiqueta_indisponivel(self):
        inst = _instancia(_envio(tracking_url="", label_url=""))
        with patch("core.logistica.acesso.pode_acessar_logistica", return_value=True), \
            patch.object(pdv.messagebox, "showerror") as erro, \
            patch.object(pdv.messagebox, "showinfo") as info, \
            patch("core.logistica.impressao_etiqueta.caminho_etiqueta_local", return_value=None), \
            patch("core.logistica.impressao_etiqueta.baixar_etiqueta") as baixar, \
            patch("core.logistica.frete.criar_etiqueta") as criar:
            inst._acao_gerar_etiqueta_pdv()
        erro.assert_called_once()
        info.assert_not_called()
        baixar.assert_not_called()
        criar.assert_not_called()

    def test_6_falha_no_download(self):
        inst = _instancia(_envio())
        with patch("core.logistica.acesso.pode_acessar_logistica", return_value=True), \
            patch.object(pdv.messagebox, "showerror") as erro, \
            patch.object(pdv.messagebox, "showinfo") as info, \
            patch("core.logistica.impressao_etiqueta.caminho_etiqueta_local", return_value=None), \
            patch("core.logistica.impressao_etiqueta.baixar_etiqueta",
                  side_effect=RuntimeError("HTTP 500")), \
            patch("core.logistica.repository.atualizar_envio") as atualizar:
            inst._acao_gerar_etiqueta_pdv()
        erro.assert_called_once()
        self.assertIn("HTTP 500", erro.call_args.args[1])
        info.assert_not_called()
        atualizar.assert_not_called()

    def test_7_licenca_inativa_bloqueia_sem_tocar_envio(self):
        inst = _instancia(_envio())
        m = self._rodar(inst, licenca=False)
        m["error"].assert_called_once()
        inst._envio_atual_pdv.assert_not_called()
        self._sem_contratar(m)

    def test_8_metodo_nao_contem_criar_etiqueta(self):
        with open(os.path.join(sys_path, "pdv.py"), encoding="utf-8") as arq:
            fonte = arq.read()
        inicio = fonte.index("def _acao_gerar_etiqueta_pdv")
        fim = fonte.index("def _acao_rastrear_pdv")
        trecho = fonte[inicio:fim]
        self.assertNotIn("criar_etiqueta", trecho)
        self.assertNotIn('"volumes": []', trecho)
        self.assertNotIn('"remetente": {}', trecho)


class TestI18nF2(unittest.TestCase):
    def test_chaves_pdv_log_etq_nos_tres_idiomas(self):
        base = os.path.join(sys_path, "locales")
        dados = {}
        for nome in ("pt_BR.json", "en_US.json", "es_UY.json"):
            with open(os.path.join(base, nome), encoding="utf-8") as arq:
                dados[nome] = json.load(arq)
        chaves = {k for k in dados["pt_BR.json"] if k.startswith("pdv_log_etq_")}
        self.assertGreaterEqual(len(chaves), 6)
        for nome, d in dados.items():
            for chave in chaves:
                self.assertIn(chave, d, msg=f"{nome}:{chave}")
                campos_pt = {n for _l, n, _s, _c in string.Formatter().parse(dados["pt_BR.json"][chave]) if n}
                campos = {n for _l, n, _s, _c in string.Formatter().parse(d[chave]) if n}
                self.assertEqual(campos, campos_pt, msg=f"{nome}:{chave}")


if __name__ == "__main__":
    unittest.main()
