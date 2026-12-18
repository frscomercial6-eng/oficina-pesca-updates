# -*- coding: utf-8 -*-
"""Rota de token OAuth da Central (desktop) e callback — sem rede/Supabase real."""

import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

sys_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys_path not in sys.path:
    sys_path.insert(0, sys_path)

import infra.central_api as central_api  # noqa: E402
from infra.central_api import callback_oauth, obter_token_oauth  # noqa: E402


def _auth_ok():
    auth = Mock()
    auth.require_installation.return_value = SimpleNamespace(oficina_id="oficina-1")
    return auth


def test_token_oauth_retorna_token_acesso():
    gerente = Mock()
    gerente.obter_token_acesso.return_value = "tok-xyz"
    with patch.object(central_api, "_auth", return_value=_auth_ok()), \
        patch.object(central_api, "GerenciadorOAuth", return_value=gerente):
        resp = obter_token_oauth("melhor_envio", token="bearer")
    assert resp == {"provider": "melhor_envio", "access_token": "tok-xyz"}
    gerente.obter_token_acesso.assert_called_once_with("oficina-1", "melhor_envio")


def test_token_oauth_nao_conectado_404():
    gerente = Mock()
    gerente.obter_token_acesso.return_value = None
    with patch.object(central_api, "_auth", return_value=_auth_ok()), \
        patch.object(central_api, "GerenciadorOAuth", return_value=gerente):
        with pytest.raises(HTTPException) as erro:
            obter_token_oauth("superfrete", token="bearer")
    assert erro.value.status_code == 404


def test_token_oauth_provedor_invalido_400():
    with patch.object(central_api, "_auth", return_value=_auth_ok()):
        with pytest.raises(HTTPException) as erro:
            obter_token_oauth("provedor-x", token="bearer")
    assert erro.value.status_code == 400


def test_callback_sem_code_state_disponivel():
    resp = callback_oauth("superfrete")
    assert resp["status"] == "disponivel"
    assert resp["provider"] == "superfrete"


def test_callback_erro_provedor():
    resp = callback_oauth(
        "melhor_envio", error="access_denied", error_description="negado"
    )
    assert resp["status"] == "erro"
    assert resp["error"] == "access_denied"
