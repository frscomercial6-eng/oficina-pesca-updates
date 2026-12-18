# -*- coding: utf-8 -*-
"""Testes do contrato/validação de volumes (Etapa 5D.3.1).

Funções puras; não acessam banco. Verifica também que a validação não dispara
nenhuma conexão.
"""

import json
import math
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import config

config.CAMINHO_LOG = os.path.join(tempfile.mkdtemp(prefix="log_pacote_test_"), "teste.log")

from core.logistica import service
from core.logistica.models import Volume
from core.logistica.service import (
    calcular_peso_total,
    calcular_quantidade_volumes,
    desserializar_volumes,
    normalizar_volume,
    normalizar_volumes,
    serializar_volumes,
    validar_volume,
    validar_volumes_envio,
)

_VOLUME_VALIDO = {
    "peso_kg": 0.3,
    "altura_cm": 10.0,
    "largura_cm": 20.0,
    "comprimento_cm": 30.0,
    "tipo_embalagem": "caixa",
}


class TestVolumeModel(unittest.TestCase):
    def test_dataclass_roundtrip(self):
        v = Volume.from_dict(_VOLUME_VALIDO)
        self.assertEqual(v.peso_kg, 0.3)
        self.assertEqual(v.tipo_embalagem, "caixa")
        self.assertEqual(v.to_dict()["altura_cm"], 10.0)

    def test_tipo_embalagem_opcional(self):
        v = Volume.from_dict({k: val for k, val in _VOLUME_VALIDO.items() if k != "tipo_embalagem"})
        self.assertEqual(v.tipo_embalagem, "")


class TestValidacaoVolume(unittest.TestCase):
    def test_volume_valido(self):
        ok, msg = validar_volume(_VOLUME_VALIDO)
        self.assertTrue(ok, msg)

    def test_peso_zero(self):
        v = dict(_VOLUME_VALIDO, peso_kg=0)
        ok, _ = validar_volume(v)
        self.assertFalse(ok)

    def test_peso_negativo(self):
        v = dict(_VOLUME_VALIDO, peso_kg=-1)
        ok, _ = validar_volume(v)
        self.assertFalse(ok)

    def test_dimensoes_zero_ou_negativas(self):
        for campo in ("altura_cm", "largura_cm", "comprimento_cm"):
            for ruim in (0, -5):
                v = dict(_VOLUME_VALIDO)
                v[campo] = ruim
                ok, _ = validar_volume(v)
                self.assertFalse(ok, f"{campo}={ruim} deveria ser inválido")

    def test_campos_ausentes(self):
        for campo in ("peso_kg", "altura_cm", "largura_cm", "comprimento_cm"):
            v = {k: val for k, val in _VOLUME_VALIDO.items() if k != campo}
            ok, msg = validar_volume(v)
            self.assertFalse(ok, campo)
            self.assertIn(campo, msg)

    def test_texto_nao_numerico(self):
        v = dict(_VOLUME_VALIDO, peso_kg="abc")
        ok, _ = validar_volume(v)
        self.assertFalse(ok)

    def test_booleanos(self):
        for campo in ("peso_kg", "altura_cm", "largura_cm", "comprimento_cm"):
            v = dict(_VOLUME_VALIDO)
            v[campo] = True
            ok, _ = validar_volume(v)
            self.assertFalse(ok, campo)

    def test_nan_e_infinito(self):
        for ruim in (float("nan"), float("inf"), float("-inf")):
            v = dict(_VOLUME_VALIDO, peso_kg=ruim)
            ok, _ = validar_volume(v)
            self.assertFalse(ok)
        self.assertTrue(math.isnan(float("nan")))

    def test_nao_dict(self):
        ok, _ = validar_volume(["x"])
        self.assertFalse(ok)

    def test_inteiro_extremamente_grande(self):
        v = dict(_VOLUME_VALIDO, peso_kg=10 ** 10000)
        ok, _ = validar_volume(v)
        self.assertFalse(ok)


class TestFuncoes(unittest.TestCase):
    def test_varios_volumes_peso_total(self):
        volumes = [
            _VOLUME_VALIDO,
            {"peso_kg": 1.5, "altura_cm": 5, "largura_cm": 5, "comprimento_cm": 5},
        ]
        self.assertEqual(calcular_quantidade_volumes(volumes), 2)
        self.assertAlmostEqual(calcular_peso_total(volumes), 1.8)

    def test_quantidade_um(self):
        self.assertEqual(calcular_quantidade_volumes([_VOLUME_VALIDO]), 1)

    def test_serializar_e_recuperar(self):
        texto = serializar_volumes([_VOLUME_VALIDO])
        dados = json.loads(texto)
        self.assertIn("volumes", dados)
        self.assertEqual(len(dados["volumes"]), 1)
        # Não duplica quantidade/peso total no JSON.
        self.assertNotIn("quantidade_volumes", dados)
        self.assertNotIn("peso_total_kg", dados)

        recuperados = desserializar_volumes(texto)
        self.assertEqual(len(recuperados), 1)
        self.assertEqual(recuperados[0]["peso_kg"], 0.3)

    def test_tipo_embalagem_opcional_serializacao(self):
        sem_tipo = {k: val for k, val in _VOLUME_VALIDO.items() if k != "tipo_embalagem"}
        texto = serializar_volumes([sem_tipo])
        recuperados = desserializar_volumes(texto)
        self.assertEqual(recuperados[0]["tipo_embalagem"], "")

    def test_normalizar_preserva_precisao(self):
        v = normalizar_volume(dict(_VOLUME_VALIDO, peso_kg=0.123456789))
        self.assertEqual(v["peso_kg"], 0.123456789)

    def test_normalizar_volumes_invalido_levanta(self):
        with self.assertRaises(ValueError):
            normalizar_volumes([dict(_VOLUME_VALIDO, peso_kg=0)])

    def test_lista_vazia(self):
        ok, msg = validar_volumes_envio([])
        self.assertFalse(ok)
        self.assertIn("ao menos um volume", msg)

    def test_validar_volumes_envio_ok(self):
        ok, msg = validar_volumes_envio([_VOLUME_VALIDO])
        self.assertTrue(ok, msg)

    def test_validar_volumes_envio_invalido(self):
        ok, _ = validar_volumes_envio([dict(_VOLUME_VALIDO, comprimento_cm=-1)])
        self.assertFalse(ok)


class TestCompatibilidade(unittest.TestCase):
    def test_json_antigo_vazio(self):
        self.assertEqual(desserializar_volumes(""), [])
        self.assertEqual(desserializar_volumes(None), [])
        self.assertEqual(desserializar_volumes("   "), [])

    def test_json_antigo_invalido(self):
        self.assertEqual(desserializar_volumes("{nao json"), [])
        self.assertEqual(desserializar_volumes("123"), [])

    def test_json_sem_chave_volumes(self):
        self.assertEqual(desserializar_volumes('{"outro": 1}'), [])

    def test_peso_legado_nao_vira_volume(self):
        # Apenas peso escalar legado: não deve gerar volume.
        self.assertEqual(desserializar_volumes("0.3"), [])

    def test_registro_antigo_legivel(self):
        # dict antigo com dims_json vazio continua representando ausência.
        envio_antigo = {"peso": 0.3, "dims_json": ""}
        self.assertEqual(desserializar_volumes(envio_antigo["dims_json"]), [])
        self.assertEqual(envio_antigo["peso"], 0.3)


class TestSemBanco(unittest.TestCase):
    def test_validacao_nao_acessa_banco(self):
        with patch("config.get_db_connection") as mock_conn:
            validar_volumes_envio([_VOLUME_VALIDO])
            serializar_volumes([_VOLUME_VALIDO])
            desserializar_volumes(serializar_volumes([_VOLUME_VALIDO]))
            mock_conn.assert_not_called()


if __name__ == "__main__":
    unittest.main()