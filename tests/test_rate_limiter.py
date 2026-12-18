# -*- coding: utf-8 -*-
"""Testes para o RateLimiter de infra/central_api.py.

Cobre:
- Fallback local (memória do processo) quando o modo distribuído está desativado.
- Backend Supabase via função RPC ``frs_rate_limit_check`` (mockado).
- Fallback para local quando o backend Supabase está indisponível.
- Limite de requisições excedido.
"""

from __future__ import annotations

import threading
from unittest.mock import patch

import infra.central_api as central_api
from infra.central_api import RateLimiter, _RATE_MAX_REQUESTS, _RATE_WINDOW_SECONDS


class _FakeRpcResponse:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self


class _FakeSupabaseClient:
    def __init__(self, rpc_return=None, rpc_error=None):
        self._rpc_return = rpc_return
        self._rpc_error = rpc_error
        self.calls = []

    def rpc(self, function, parameters):
        self.calls.append((function, parameters))
        if self._rpc_error is not None:
            raise self._rpc_error
        return _FakeRpcResponse(self._rpc_return)


def _make_limiter(supabase_client=None):
    """Cria um RateLimiter com o cliente Supabase injetado (mockado)."""
    limiter = RateLimiter()
    if supabase_client is not None:
        patcher = patch(
            "infra.central_api.get_supabase_admin_client_cached",
            return_value=supabase_client,
        )
        patcher.start()
        limiter._supabase_patcher = patcher
    else:
        limiter._supabase_patcher = None
    return limiter


def _stop_limiter(limiter):
    if limiter._supabase_patcher is not None:
        limiter._supabase_patcher.stop()


def test_fallback_local_permite_requisicoes_dentro_do_limite():
    central_api._RATE_WINDOWS.clear()
    try:
        limiter = _make_limiter()
        for i in range(60):
            assert limiter.check(f"chave-local-{i}") is True
    finally:
        central_api._RATE_WINDOWS.clear()


def test_fallback_local_bloqueia_apos_limite():
    central_api._RATE_WINDOWS.clear()
    try:
        limiter = _make_limiter()
        chave = "chave-bloqueio-local"
        for _ in range(60):
            assert limiter.check(chave) is True
        assert limiter.check(chave) is False
    finally:
        central_api._RATE_WINDOWS.clear()


def test_fallback_local_respeita_max_requests_mockado():
    central_api._RATE_WINDOWS.clear()
    try:
        central_api._RATE_MAX_REQUESTS = 3
        limiter = _make_limiter()
        chave = "chave-limite-3"
        assert limiter.check(chave) is True
        assert limiter.check(chave) is True
        assert limiter.check(chave) is True
        assert limiter.check(chave) is False
    finally:
        central_api._RATE_MAX_REQUESTS = _RATE_MAX_REQUESTS
        central_api._RATE_WINDOWS.clear()


def _set_distributed(enabled: bool):
    central_api._RATE_DISTRIBUTED_ENABLED = enabled


def test_backend_supabase_retorna_bool_direto():
    central_api._RATE_WINDOWS.clear()
    try:
        _set_distributed(True)
        client = _FakeSupabaseClient(rpc_return=[True])
        limiter = _make_limiter(client)
        try:
            assert limiter.check("chave-supabase") is True
            assert client.calls == [("frs_rate_limit_check", {
                "p_key": "chave-supabase",
                "p_window_seconds": int(_RATE_WINDOW_SECONDS),
                "p_max_requests": int(_RATE_MAX_REQUESTS),
            })]
        finally:
            _stop_limiter(limiter)
    finally:
        _set_distributed(False)
        central_api._RATE_WINDOWS.clear()


def test_backend_supabase_retorna_falso_bloqueado():
    central_api._RATE_WINDOWS.clear()
    try:
        _set_distributed(True)
        client = _FakeSupabaseClient(rpc_return=[False])
        limiter = _make_limiter(client)
        try:
            assert limiter.check("chave-bloqueada") is False
        finally:
            _stop_limiter(limiter)
    finally:
        _set_distributed(False)
        central_api._RATE_WINDOWS.clear()


def test_backend_supabase_indisponivel_faz_fallback_local():
    central_api._RATE_WINDOWS.clear()
    try:
        _set_distributed(True)
        client = _FakeSupabaseClient(rpc_error=RuntimeError("fora do ar"))
        limiter = _make_limiter(client)
        try:
            assert limiter.check("chave-fallback") is True
            assert limiter.check("chave-fallback") is True
        finally:
            _stop_limiter(limiter)
    finally:
        _set_distributed(False)
        central_api._RATE_WINDOWS.clear()


def test_backend_supabase_dados_invalidos_retorna_none_fallback_local():
    central_api._RATE_WINDOWS.clear()
    try:
        _set_distributed(True)
        client = _FakeSupabaseClient(rpc_return=[])
        limiter = _make_limiter(client)
        try:
            assert limiter.check("chave-dados-vazios") is True
        finally:
            _stop_limiter(limiter)
    finally:
        _set_distributed(False)
        central_api._RATE_WINDOWS.clear()


def test_rate_limiter_singleton_usa_fallback_local_por_padrao():
    central_api._RATE_WINDOWS.clear()
    try:
        assert central_api._rate_limiter.check("chave-singleton") is True
    finally:
        central_api._RATE_WINDOWS.clear()
