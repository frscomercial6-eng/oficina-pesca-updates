# -*- coding: utf-8 -*-
"""Regressao beta 1.0.68: retorno de cliente na tela de Nova O.S.

O callback de cadastro/selecao devolvia o dicionario completo e a tela
inseria ``str(dict)`` no campo do cliente. Estes testes garantem:
nome/telefone na interface, registro completo e ID preservados internamente.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ.setdefault("OFP_DB_PATH", os.path.join(tempfile.mkdtemp(prefix="ofp_os_cliente_"), "oficina.db"))

import tela_os  # noqa: E402


class _Entry:
    def __init__(self, value: str = ""):
        self.value = value

    def get(self, *_args, **_kwargs):
        return self.value

    def delete(self, *_args, **_kwargs):
        self.value = ""

    def insert(self, _index, value):
        self.value = value

    def focus_set(self):
        pass


def _nova_tela_fake():
    cls = next(
        c for c in vars(tela_os).values()
        if isinstance(c, type) and "preencher_cliente_da_consulta" in vars(c)
    )
    obj = object.__new__(cls)
    obj.txt_cliente = _Entry()
    obj.txt_fone = _Entry()
    obj.txt_end_cliente = _Entry()
    obj.txt_equip = _Entry()
    return obj


BUG_DICT = {
    'nome': 'CLIENTE TESTA BETA', 'telefone': '123456789', 'email': '',
    'cpf_cnpj': '', 'cpf_cnpj_normalizado': '', 'cep': '', 'rua': '',
    'numero': '', 'bairro': '', 'cidade': '', 'estado': '', 'id': 1,
}


class TestRetornoClienteOS(unittest.TestCase):
    def test_nome_do_retorno_dict_e_str(self):
        self.assertEqual(tela_os._nome_cliente_do_retorno(BUG_DICT), "CLIENTE TESTA BETA")
        self.assertEqual(tela_os._nome_cliente_do_retorno("  MARIA  "), "MARIA")
        self.assertEqual(tela_os._nome_cliente_do_retorno(None), "")
        self.assertEqual(tela_os._nome_cliente_do_retorno({}), "")

    def test_id_do_retorno(self):
        self.assertEqual(tela_os._id_cliente_do_retorno(BUG_DICT), 1)
        self.assertEqual(tela_os._id_cliente_do_retorno({"id": "42"}), 42)
        self.assertIsNone(tela_os._id_cliente_do_retorno({"id": ""}))
        self.assertIsNone(tela_os._id_cliente_do_retorno({"id": "x"}))
        self.assertIsNone(tela_os._id_cliente_do_retorno("CLIENTE TESTA BETA"))

    def test_preencher_da_consulta_exibe_apenas_nome_e_telefone(self):
        tela = _nova_tela_fake()
        tela.preencher_cliente_da_consulta(dict(BUG_DICT))
        self.assertEqual(tela.txt_cliente.get(), "CLIENTE TESTA BETA")
        self.assertEqual(tela.txt_fone.get(), "123456789")
        for campo in (tela.txt_cliente.get(), tela.txt_fone.get(), tela.txt_end_cliente.get()):
            self.assertNotIn("{", campo)
            self.assertNotIn("cpf_cnpj", campo)
            self.assertNotEqual(campo, str(BUG_DICT))
        self.assertEqual(tela._cliente_os_id, 1)
        self.assertEqual(tela._cliente_os_registro["cpf_cnpj_normalizado"], "")
        self.assertEqual(tela._cliente_os_registro["nome"], "CLIENTE TESTA BETA")

    def test_preencher_da_consulta_formato_lista_whatsapp_endereco(self):
        tela = _nova_tela_fake()
        tela.preencher_cliente_da_consulta({
            "id": 9, "nome": "JOAO PESCA", "whatsapp": "11999990000",
            "endereco": "RUA A, 10",
        })
        self.assertEqual(tela.txt_cliente.get(), "JOAO PESCA")
        self.assertEqual(tela.txt_fone.get(), "11999990000")
        self.assertEqual(tela.txt_end_cliente.get(), "RUA A, 10")
        self.assertEqual(tela._cliente_os_id, 9)

    def test_preencher_por_nome_preserva_id_resolvido(self):
        tela = _nova_tela_fake()
        resolvido = {"id": 7, "nome": "CLIENTE TESTA BETA", "telefone": "123456789"}
        with patch.object(tela_os, "obter_cliente_por_nome_telefone", return_value=resolvido):
            tela._preencher_cliente(
                ("CLIENTE TESTA BETA", "123456789", "RUA B", "20", "CENTRO", "SAO PAULO", "SP")
            )
        self.assertEqual(tela.txt_cliente.get(), "CLIENTE TESTA BETA")
        self.assertEqual(tela.txt_fone.get(), "123456789")
        self.assertNotIn("{", tela.txt_cliente.get())
        self.assertEqual(tela._cliente_os_id, 7)
        self.assertEqual(tela._cliente_os_registro["nome"], "CLIENTE TESTA BETA")

    def test_contrato_payload_clientes_padrao_e_completo(self):
        tmp_db = os.path.join(tempfile.mkdtemp(prefix="ofp_os_cliente_cli_"), "oficina.db")
        env = dict(os.environ, OFP_DB_PATH=tmp_db)
        codigo = (
            "import json\n"
            "from clientes import _payload_retorno_ao_salvar\n"
            "dados = {'nome': 'CLIENTE TESTA BETA', 'telefone': '123456789', 'id': 1}\n"
            "padrao = _payload_retorno_ao_salvar(dados, False)\n"
            "completo = _payload_retorno_ao_salvar(dados, True)\n"
            "print(json.dumps({'padrao_tipo': type(padrao).__name__, 'padrao': padrao, "
            "'completo_tipo': type(completo).__name__, 'completo_id': completo.get('id')}))\n"
        )
        out = subprocess.run(
            [sys.executable, "-c", codigo],
            cwd=str(REPO), env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        resultado = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(resultado["padrao_tipo"], "str")
        self.assertEqual(resultado["padrao"], "CLIENTE TESTA BETA")
        self.assertEqual(resultado["completo_tipo"], "dict")
        self.assertEqual(resultado["completo_id"], 1)


if __name__ == "__main__":
    unittest.main()
